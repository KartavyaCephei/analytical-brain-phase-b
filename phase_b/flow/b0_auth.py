"""B0: token check (plan Step 4a). The tenant and the roles come only from a verified token.

Only RS256 and ES256 are accepted. The header algorithm is checked BEFORE the signature, so the
library never picks the algorithm from the token (no `none`, no HS*). Every refusal writes exactly
one audit row under the sentinel tenant; the claimed tenant is stored only as an HMAC-SHA256 keyed
by the required secret PHASE_B_AUDIT_HMAC_KEY. Audience, issuer and that key are configuration:
unset or blank (or a key under config.AUDIT_HMAC_KEY_MIN_BYTES bytes) -> AuthConfigError before any
token data is read (fail closed, no audit row). A verified tenant_id must match
config.TENANT_ID_PATTERN, else the refusal reason is "bad_tenant_id"."""
from __future__ import annotations

import hashlib
import hmac
import logging
import math
import os
import re
import time
import unicodedata

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from phase_b import config
from phase_b.contracts.user import UserContext
from phase_b.db import connect

log = logging.getLogger(__name__)

SENTINEL_TENANT ="_unauthenticated"
REQUIRED_CLAIMS = ("sub", "tenant_id", "roles", "exp", "iat", "iss", "aud")


class AuthRefused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class AuthConfigError(Exception):
    """A server setting (verification key, audience, issuer, audit HMAC key) is missing or unusable.
    Not a token refusal: no audit row."""


def mint_test_token(*, private_key: str, tenant_id: str, user_id: str, roles: list[str],
                    audience: str, issuer: str, attributes: dict | None = None,
                    tz: str | None = None, ttl_seconds: int | None = None,
                    algorithm: str = "RS256") -> str:
    """Test helper: sign a token with a throw-away private key."""
    if ttl_seconds is None:
        ttl_seconds = config.LIMITS.test_token_ttl_seconds
    now = int(time.time())
    claims: dict = {"sub": user_id, "tenant_id": tenant_id, "roles": list(roles),
                    "exp": now + ttl_seconds, "iat": now, "iss": issuer, "aud": audience}
    if attributes is not None:
        claims["attributes"] = attributes
    if tz is not None:
        claims["tz"] = tz
    return jwt.encode(claims, private_key, algorithm=algorithm)


def _claimed_tenant_hmac(token, hmac_key: str) -> str | None:
    """HMAC-SHA256 (keyed by the server secret) of the unverified claimed tenant, or None.
    Never raises, whatever the input. A plain hash would let anyone with read access to the
    audit table confirm a guessed tenant name; the keyed HMAC does not."""
    try:
        payload = jwt.decode(token, options={"verify_signature": False})
        claimed = payload.get("tenant_id") if isinstance(payload, dict) else None
        if not isinstance(claimed, str) or not claimed:
            return None
        # "surrogatepass": the unverified JSON may carry a lone surrogate; the hash must not raise.
        # Non-string, empty or missing claimed tenant -> None (documented choice).
        return hmac.new(hmac_key.encode("utf-8"), claimed.encode("utf-8", "surrogatepass"),
                        hashlib.sha256).hexdigest()
    except Exception:                                  # token-controlled data: no exception escapes
        return None


def _has_lone_surrogate(value) -> bool:
    """True if any string (key or value, nested) cannot be encoded as strict UTF-8."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return True
        return False
    if isinstance(value, dict):
        return any(_has_lone_surrogate(k) or _has_lone_surrogate(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_lone_surrogate(v) for v in value)
    return False


def _refuse(token: str, reason: str, audit_conn, hmac_key: str) -> AuthRefused:
    payload = {"reason": reason, "claimed_tenant_hmac": _claimed_tenant_hmac(token, hmac_key)}
    from psycopg.types.json import Jsonb
    with connect.tenant_scope(audit_conn, SENTINEL_TENANT):
        audit_conn.execute(
            "INSERT INTO phase_b.security_audit (tenant_id, event, payload) VALUES (%s, %s, %s)",
            (SENTINEL_TENANT, "auth_refused", Jsonb(payload)))
    return AuthRefused(reason)


def _config_error() -> AuthConfigError:
    log.error("auth config error: verification key unusable")   # operator trace, no key text
    return AuthConfigError("verification key cannot be used")


def _required_setting(value, env_name: str) -> str:
    """`value` if given, else the environment variable read now. Not a str or blank -> config
    error (with a blank issuer PyJWT skips or weakens the iss check). Logs the name, never a value."""
    if value is None:
        value = os.environ.get(env_name)
    if not isinstance(value, str) or not value.strip():
        log.error("auth config error: %s unset or blank", env_name)
        raise AuthConfigError(f"{env_name} unset or blank")
    try:
        value.encode("utf-8")                          # strict: a lone surrogate is not text
    except UnicodeEncodeError:
        log.error("auth config error: %s not valid UTF-8", env_name)
        raise AuthConfigError(f"{env_name} not valid UTF-8") from None
    return value


def _audit_hmac_key() -> str:
    """PHASE_B_AUDIT_HMAC_KEY: required, and at least AUDIT_HMAC_KEY_MIN_BYTES bytes after strict
    UTF-8 encoding (bytes, not characters: the HMAC uses the encoded bytes)."""
    key = _required_setting(None, config.AUDIT_HMAC_KEY_ENV)
    if len(key.encode("utf-8")) < config.AUDIT_HMAC_KEY_MIN_BYTES:
        log.error("auth config error: %s shorter than the minimum length",
                  config.AUDIT_HMAC_KEY_ENV)
        raise AuthConfigError(f"{config.AUDIT_HMAC_KEY_ENV} shorter than the minimum length")
    return key


def _expected_algorithm(public_key: str) -> str:
    """The one algorithm the server key allows: RSA -> RS256, EC P-256 -> ES256, else a config error."""
    try:
        key = serialization.load_pem_public_key(
            public_key.encode() if isinstance(public_key, str) else public_key)
    except Exception:                                  # any load failure means an unusable key
        raise _config_error() from None
    if isinstance(key, rsa.RSAPublicKey):
        return "RS256"
    if isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1):
        return "ES256"
    raise _config_error()


class _Reject(Exception):
    """Internal: a refusal reason found while processing token data. Audited once, by verify_token."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _bad_text(value) -> bool:
    """True for an identity claim (tenant_id, sub) that is not a str, is blank (empty or only
    whitespace), or has a control (Cc) or invisible format (Cf, e.g. zero-width) character."""
    if not isinstance(value, str) or not value.strip():
        return True
    return any(unicodedata.category(c) in ("Cc", "Cf") for c in value)


_TENANT_ID_RE = re.compile(config.TENANT_ID_PATTERN)


def _valid_tenant_id(value) -> bool:
    """The whole string matches TENANT_ID_PATTERN (fullmatch: '$' alone would let 'abc\\n' in)."""
    return isinstance(value, str) and _TENANT_ID_RE.fullmatch(value) is not None


def _check_claims(claims: dict) -> UserContext:
    if _has_lone_surrogate(claims):                   # signed, but not valid text: refuse cleanly
        raise _Reject("bad_claim")
    if claims["tenant_id"] == SENTINEL_TENANT:
        raise _Reject("reserved_tenant")
    iat = claims["iat"]
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or not math.isfinite(iat):
        raise _Reject("bad_claim")
    if _bad_text(claims["tenant_id"]) or _bad_text(claims["sub"]):
        raise _Reject("bad_claim")
    if not _valid_tenant_id(claims["tenant_id"]):     # e.g. ':' breaks the thread-id prefix
        raise _Reject("bad_tenant_id")
    attributes = claims.get("attributes", {})
    if not isinstance(attributes, dict):
        raise _Reject("bad_claim")
    try:
        return UserContext(tenant_id=claims["tenant_id"], user_id=claims["sub"],
                           roles=claims["roles"], attributes=attributes,
                           timezone=claims.get("tz"))
    except ValueError:
        raise _Reject("bad_claim") from None          # claim of the wrong shape


def _verify(token, public_key: str, audience: str, issuer: str) -> UserContext:
    """All token-controlled processing. Raises _Reject, AuthConfigError, or anything unexpected."""
    expected = _expected_algorithm(public_key)       # FIRST: from the SERVER key, never the token
    if not isinstance(token, str):
        raise _Reject("malformed")
    try:
        token.encode("utf-8")                         # strict: a lone surrogate is not text
    except UnicodeEncodeError:
        raise _Reject("malformed") from None
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError:
        raise _Reject("malformed") from None          # not a decodable token
    if alg not in config.JWT_ALGORITHMS or alg != expected:
        raise _Reject("bad_algorithm")
    try:
        claims = jwt.decode(token, public_key, algorithms=[expected], audience=audience,
                            issuer=issuer,
                            options={"require": list(REQUIRED_CLAIMS)})
    except jwt.ExpiredSignatureError:
        raise _Reject("expired") from None
    except jwt.ImmatureSignatureError:
        raise _Reject("not_yet_valid") from None
    except jwt.InvalidIssuedAtError:
        raise _Reject("bad_claim") from None          # iat is not a usable number
    except jwt.InvalidAudienceError:
        raise _Reject("bad_audience") from None
    except jwt.InvalidIssuerError:
        raise _Reject("bad_issuer") from None
    except jwt.MissingRequiredClaimError:
        raise _Reject("missing_claim") from None
    except jwt.InvalidAlgorithmError:
        raise _Reject("bad_algorithm") from None
    except jwt.InvalidKeyError:
        # the SERVER key is unusable: a configuration fault, not a token refusal (no audit row)
        raise _config_error() from None
    except (jwt.exceptions.InvalidSubjectError, jwt.exceptions.InvalidJTIError):
        raise _Reject("bad_claim") from None          # non-string sub / jti
    except jwt.InvalidSignatureError:                 # a subclass of DecodeError: keep it first
        raise _Reject("bad_signature") from None
    except jwt.DecodeError:
        raise _Reject("malformed") from None          # segments or payload undecodable
    except jwt.PyJWTError:
        raise _Reject("bad_signature") from None
    return _check_claims(claims)


def verify_token(token: str, *, public_key: str, audit_conn, audience: str | None = None,
                 issuer: str | None = None) -> UserContext:
    """Total: every failure on token-controlled data ends in AuthRefused with exactly one audit row
    (an unexpected error counts as "malformed"). Only AuthConfigError and an error of the audit
    INSERT itself can escape. BaseException (Ctrl-C etc.) is never caught.

    Settings are checked first, before any token data: audience / issuer omitted (None) are read
    from PHASE_B_JWT_AUDIENCE / PHASE_B_JWT_ISSUER now; the audit HMAC key comes only from
    PHASE_B_AUDIT_HMAC_KEY. Any of them unset or blank (also whitespace), or the HMAC key shorter
    than config.AUDIT_HMAC_KEY_MIN_BYTES bytes (strict UTF-8) -> AuthConfigError."""
    audience = _required_setting(audience, config.JWT_AUDIENCE_ENV)
    issuer = _required_setting(issuer, config.JWT_ISSUER_ENV)
    hmac_key = _audit_hmac_key()
    try:
        return _verify(token, public_key, audience, issuer)
    except AuthConfigError:
        raise
    except _Reject as r:
        reason = r.reason
    except Exception:                                  # unknown error on token data -> malformed
        log.warning("auth: unexpected error while checking a token")
        reason = "malformed"
    raise _refuse(token, reason, audit_conn, hmac_key)  # the one audit row
