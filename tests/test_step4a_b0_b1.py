"""Step 4a tests, B0 (token check) and B1 (load context) (plan Step 4a, tests 14-20).
Throw-away RSA / EC keys are made in the test. Data tests run on F-alpha and F-beta."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b0_auth
from phase_b.flow.b0_auth import SENTINEL_TENANT, AuthRefused, mint_test_token, verify_token
from phase_b.flow.b1_load import LoadedContext, LoadRefused, load, policy_hash
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4

AUD, ISS = "aud_placeholder", "iss_placeholder"
CLAIMED_TENANT = "t_claimed_placeholder"
# Throw-away value for tests only; never a real key.
TEST_HMAC_KEY = "test-only-audit-hmac-key-placeholder"
HMAC_ENV, AUD_ENV, ISS_ENV = "PHASE_B_AUDIT_HMAC_KEY", "PHASE_B_JWT_AUDIENCE", "PHASE_B_JWT_ISSUER"


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    """Every B0 test runs with the throw-away HMAC key and the test audience / issuer set."""
    monkeypatch.setenv(HMAC_ENV, TEST_HMAC_KEY)
    monkeypatch.setenv(AUD_ENV, AUD)
    monkeypatch.setenv(ISS_ENV, ISS)


def _hmac(value: str, key: str = TEST_HMAC_KEY) -> str:
    return hmac.new(key.encode(), value.encode("utf-8", "surrogatepass"),
                    hashlib.sha256).hexdigest()


# ---------- keys ----------
def _pem(private, public) -> tuple[str, str]:
    priv = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()
    pub = public.public_bytes(serialization.Encoding.PEM,
                              serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv, pub


def _rsa() -> tuple[str, str]:
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return _pem(k, k.public_key())


def _ec() -> tuple[str, str]:
    k = ec.generate_private_key(ec.SECP256R1())
    return _pem(k, k.public_key())


@pytest.fixture(scope="module")
def keys():
    return SimpleNamespace(rsa=_rsa(), rsa_other=_rsa(), ec=_ec())


def _mint(priv, **kw) -> str:
    args = dict(private_key=priv, tenant_id=CLAIMED_TENANT, user_id="user_1", roles=["role_x"],
                audience=AUD, issuer=ISS)
    args.update(kw)
    return mint_test_token(**args)


def _claims(**kw) -> dict:
    now = int(time.time())
    c = {"sub": "user_1", "tenant_id": CLAIMED_TENANT, "roles": ["role_x"], "exp": now + 300,
         "iat": now, "iss": ISS, "aud": AUD}
    c.update(kw)
    return {k: v for k, v in c.items() if v is not ...}


# ---------- audit rows ----------
def _audit_rows(app_conn) -> list[tuple]:
    with connect.tenant_scope(app_conn, SENTINEL_TENANT):
        return app_conn.execute(
            "SELECT event, payload FROM phase_b.security_audit ORDER BY id").fetchall()


def _refused(app_conn, token, public_key, **kw) -> tuple[AuthRefused, list[tuple]]:
    before = _audit_rows(app_conn)
    with pytest.raises(AuthRefused) as ei:
        verify_token(token, public_key=public_key, audience=kw.get("audience", AUD),
                     issuer=kw.get("issuer", ISS), audit_conn=app_conn)
    after = _audit_rows(app_conn)
    return ei.value, after[len(before):]


def _assert_one_audit_row(new_rows, reason: str, claimed: str | None = CLAIMED_TENANT):
    assert len(new_rows) == 1, "exactly one audit row per refusal"
    event, payload = new_rows[0]
    assert event == "auth_refused"
    assert payload["reason"] == reason
    if claimed is not None:
        assert payload["claimed_tenant_hmac"] == _hmac(claimed)
        assert claimed not in json.dumps(payload)           # never in clear


def test_sentinel_tenant_name():
    assert SENTINEL_TENANT == "_unauthenticated"


# ---------- 14 ----------
@pytest.mark.parametrize("algorithm", ["RS256", "ES256"])
def test_valid_token_gives_user_context(app_conn, keys, algorithm):
    priv, pub = keys.rsa if algorithm == "RS256" else keys.ec
    token = _mint(priv, algorithm=algorithm, attributes={"attr_a": ["v1", "v2"]},
                  tz="Etc/GMT-3", roles=["role_x", "role_y"])
    before = _audit_rows(app_conn)
    user = verify_token(token, public_key=pub, audience=AUD, issuer=ISS, audit_conn=app_conn)
    assert isinstance(user, UserContext)
    assert user.tenant_id == CLAIMED_TENANT and user.user_id == "user_1"
    assert user.roles == ["role_x", "role_y"]
    assert user.attributes == {"attr_a": ["v1", "v2"]}
    assert user.timezone == "Etc/GMT-3"
    assert user.policy_hash is None                         # B1 sets it, not B0
    assert _audit_rows(app_conn) == before                  # no audit row for a good token


def test_valid_token_without_optional_claims(app_conn, keys):
    priv, pub = keys.rsa
    user = verify_token(_mint(priv), public_key=pub, audience=AUD, issuer=ISS, audit_conn=app_conn)
    assert user.attributes == {} and user.timezone is None and user.policy_hash is None


# ---------- 15 ----------
def test_expired_token_refused_and_audited(app_conn, keys):
    priv, pub = keys.rsa
    token = _mint(priv, ttl_seconds=-60)
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "expired"
    _assert_one_audit_row(new, "expired")


# ---------- 16 ----------
def test_bad_signature_refused_and_audited(app_conn, keys):
    other_priv, _ = keys.rsa_other
    _, pub = keys.rsa
    err, new = _refused(app_conn, _mint(other_priv), pub)   # signed with another key
    assert err.reason == "bad_signature"
    _assert_one_audit_row(new, "bad_signature")


def test_hs256_and_alg_none_are_refused(app_conn, keys):
    _, pub = keys.rsa
    hs = jwt.encode(_claims(), "a-shared-secret-of-32-bytes-or-more!", algorithm="HS256")
    err, new = _refused(app_conn, hs, pub)
    assert err.reason == "bad_algorithm"
    _assert_one_audit_row(new, "bad_algorithm")
    none_token = jwt.encode(_claims(), None, algorithm="none")
    err, new = _refused(app_conn, none_token, pub)
    assert err.reason == "bad_algorithm"
    _assert_one_audit_row(new, "bad_algorithm")


# ---------- 17 ----------
@pytest.mark.parametrize("missing", ["sub", "tenant_id", "roles", "exp", "iat", "iss", "aud"])
def test_missing_claim_refused(app_conn, keys, missing):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(**{missing: ...}), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "missing_claim"
    _assert_one_audit_row(new, "missing_claim", claimed=None if missing == "tenant_id"
                          else CLAIMED_TENANT)
    assert new[0][0] == "auth_refused"


def test_wrong_audience_and_wrong_issuer_refused(app_conn, keys):
    priv, pub = keys.rsa
    token = _mint(priv)
    err, new = _refused(app_conn, token, pub, audience="aud_other")
    assert err.reason == "bad_audience"
    _assert_one_audit_row(new, "bad_audience")
    err, new = _refused(app_conn, token, pub, issuer="iss_other")
    assert err.reason == "bad_issuer"
    _assert_one_audit_row(new, "bad_issuer")


@pytest.mark.parametrize("token", ["not-a-token", "", "a.b.c"])
def test_undecodable_token_is_malformed(app_conn, keys, token):
    _, pub = keys.rsa
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)
    assert new[0][1]["claimed_tenant_hmac"] is None


def test_reserved_tenant_is_refused_and_audited(app_conn, keys):
    priv, pub = keys.rsa
    err, new = _refused(app_conn, _mint(priv, tenant_id=SENTINEL_TENANT), pub)
    assert err.reason == "reserved_tenant"
    _assert_one_audit_row(new, "reserved_tenant", claimed=SENTINEL_TENANT)


def test_iat_in_the_future_is_not_yet_valid(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(iat=int(time.time()) + 3600), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "not_yet_valid"
    _assert_one_audit_row(new, "not_yet_valid")


def test_malformed_claim_is_bad_claim(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(tz="Not/A_Zone"), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    _assert_one_audit_row(new, "bad_claim")


def _b64(obj: dict) -> str:
    import base64
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def test_good_header_garbage_payload_is_malformed(app_conn, keys):
    _, pub = keys.rsa
    token = f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.%%%not-base64%%%.c2ln"
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)
    token = f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.{_b64({'sub': 'x'})}.%%%"   # bad signature part
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)


def _forged(payload: dict) -> str:
    return f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.{_b64(payload)}.c2ln"   # junk signature


def test_forged_token_with_lone_surrogate_tenant_is_refused_and_audited(app_conn, keys):
    _, pub = keys.rsa
    token = _forged({"tenant_id": "\ud800"})
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_signature"
    assert len(new) == 1 and new[0][0] == "auth_refused"
    expected = _hmac("\ud800")
    assert new[0][1]["claimed_tenant_hmac"] == expected   # deterministic
    err2, new2 = _refused(app_conn, token, pub)
    assert new2[0][1]["claimed_tenant_hmac"] == expected


@pytest.mark.parametrize("value", [123, [], {}, None, 1.5, True])
def test_forged_token_with_non_string_tenant_is_refused_and_audited(app_conn, keys, value):
    _, pub = keys.rsa
    err, new = _refused(app_conn, _forged({"tenant_id": value}), pub)
    assert err.reason == "bad_signature"
    assert len(new) == 1 and new[0][0] == "auth_refused"
    assert new[0][1]["claimed_tenant_hmac"] is None


@pytest.mark.parametrize("claim", ["tenant_id", "sub"])
def test_signed_token_with_lone_surrogate_claim_is_bad_claim(app_conn, keys, claim):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(**{claim: "\ud800"}), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    assert len(new) == 1 and new[0][1]["reason"] == "bad_claim"


def test_signed_token_with_lone_surrogate_in_roles_or_attributes_is_bad_claim(app_conn, keys):
    priv, pub = keys.rsa
    for kw in ({"roles": ["\ud800"]}, {"attributes": {"a": ["\ud800"]}},
               {"attributes": {"\ud800": ["v"]}}):
        token = jwt.encode(_claims(**kw), priv, algorithm="RS256")
        err, new = _refused(app_conn, token, pub)
        assert err.reason == "bad_claim"
        assert len(new) == 1


def test_signed_token_with_non_string_sub_is_bad_claim(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(sub=123), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    _assert_one_audit_row(new, "bad_claim")


def test_signed_token_with_non_string_jti_is_bad_claim(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(jti=123), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    _assert_one_audit_row(new, "bad_claim")


def test_signed_non_json_payload_is_malformed_not_bad_signature(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.api_jws.encode(b"this is not json", priv, algorithm="RS256")   # valid signature
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)


# ---------- the auth path is total: any failure on token data is one audited refusal ----------
@pytest.mark.parametrize("token", ["\ud800.\ud800.\ud800", "eyJhbGciOiJSUzI1NiJ9.e30.\ud800"])
def test_surrogate_token_strings_are_malformed_and_audited(app_conn, keys, token):
    _, pub = keys.rsa
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)
    assert new[0][1]["claimed_tenant_hmac"] is None


@pytest.mark.parametrize("token", [None, 123, b"a.b.c", [], {}, 1.5])
def test_non_str_tokens_are_malformed_and_audited(app_conn, keys, token):
    _, pub = keys.rsa
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed", claimed=None)


def test_unexpected_error_while_processing_claims_is_malformed_and_audited(
        app_conn, keys, monkeypatch):
    priv, pub = keys.rsa

    def boom(_value):
        raise RuntimeError("internal step failed")
    monkeypatch.setattr(b0_auth, "_has_lone_surrogate", boom)
    err, new = _refused(app_conn, _mint(priv), pub)
    assert err.reason == "malformed"
    _assert_one_audit_row(new, "malformed")


def test_unexpected_error_in_decode_is_malformed_and_audited(app_conn, keys, monkeypatch):
    priv, pub = keys.rsa

    def boom(*a, **k):
        raise RuntimeError("decode exploded")
    monkeypatch.setattr(b0_auth.jwt, "get_unverified_header", boom)
    err, new = _refused(app_conn, _mint(priv), pub)
    assert err.reason == "malformed"
    assert len(new) == 1


def test_claimed_tenant_hmac_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(b0_auth.jwt, "decode", boom)
    assert b0_auth._claimed_tenant_hmac("a.b.c", TEST_HMAC_KEY) is None
    assert b0_auth._claimed_tenant_hmac(None, TEST_HMAC_KEY) is None
    assert b0_auth._claimed_tenant_hmac("\ud800.\ud800.\ud800", TEST_HMAC_KEY) is None


@pytest.mark.parametrize("claim", ["tenant_id", "sub"])
@pytest.mark.parametrize("value", ["", "a\x00b", "a\nb", "\x1fx", "x\x7f"])
def test_signed_empty_or_control_char_tenant_or_sub_is_bad_claim(app_conn, keys, claim, value):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(**{claim: value}), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    assert len(new) == 1 and new[0][1]["reason"] == "bad_claim"


@pytest.mark.parametrize("attrs", [0, "", [], False, "x", [1], 5])
def test_signed_non_dict_attributes_is_bad_claim(app_conn, keys, attrs):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(attributes=attrs), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    assert len(new) == 1 and new[0][1]["reason"] == "bad_claim"


@pytest.mark.parametrize("iat", ["x", float("-inf"), float("inf"), float("nan"), True, []])
def test_signed_bad_iat_is_bad_claim(app_conn, keys, iat):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(iat=iat), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    assert len(new) == 1 and new[0][1]["reason"] == "bad_claim"


def test_mint_default_ttl_comes_from_limits(keys):
    from phase_b.config import LIMITS
    priv, pub = keys.rsa
    claims = jwt.decode(_mint(priv), pub, algorithms=["RS256"], audience=AUD, issuer=ISS)
    assert claims["exp"] - claims["iat"] == LIMITS.test_token_ttl_seconds


@pytest.mark.parametrize("bad_key", ["not a pem key", "", "-----BEGIN PUBLIC KEY-----\nAAAA\n"
                                     "-----END PUBLIC KEY-----\n"])
def test_unloadable_server_key_is_a_config_error_without_audit_row(app_conn, keys, bad_key,
                                                                   caplog):
    priv, _ = keys.rsa
    before = _audit_rows(app_conn)
    with caplog.at_level("ERROR", logger="phase_b.flow.b0_auth"):
        with pytest.raises(b0_auth.AuthConfigError) as ei:
            verify_token(_mint(priv), public_key=bad_key, audience=AUD, issuer=ISS,
                         audit_conn=app_conn)
    assert not isinstance(ei.value, AuthRefused)            # a server fault, not a token refusal
    assert _audit_rows(app_conn) == before                  # no auth_refused row
    assert "auth config error: verification key unusable" in caplog.text   # operator trace
    assert "BEGIN" not in caplog.text                       # no key text in the log


@pytest.mark.parametrize("token", ["not-a-token", "", "a.b.c", None, 123, b"a.b.c", [],
                                   "\ud800.\ud800.\ud800", "eyJhbGciOiJSUzI1NiJ9.e30.x"])
def test_unusable_server_key_wins_over_any_token(app_conn, token, caplog):
    before = _audit_rows(app_conn)
    with caplog.at_level("ERROR", logger="phase_b.flow.b0_auth"):
        with pytest.raises(b0_auth.AuthConfigError):
            verify_token(token, public_key="not a pem key", audience=AUD, issuer=ISS,
                         audit_conn=app_conn)
    assert _audit_rows(app_conn) == before
    assert "auth config error: verification key unusable" in caplog.text


@pytest.mark.parametrize("claim", ["tenant_id", "sub"])
@pytest.mark.parametrize("value", [" ", "\t", "  \u00a0 ", "a\u200bb", "a\u200db", "a\u202eb",
                                   "\ufeffa"])
def test_blank_or_format_char_tenant_or_sub_is_bad_claim(app_conn, keys, claim, value):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(**{claim: value}), priv, algorithm="RS256")
    err, new = _refused(app_conn, token, pub)
    assert err.reason == "bad_claim"
    assert len(new) == 1 and new[0][1]["reason"] == "bad_claim"


def test_token_alg_not_matching_an_ec_server_key_is_bad_algorithm(app_conn, keys):
    priv, _ = keys.rsa
    _, ec_pub = keys.ec                                     # RS256 token, EC verification key
    err, new = _refused(app_conn, _mint(priv), ec_pub)
    assert err.reason == "bad_algorithm"
    _assert_one_audit_row(new, "bad_algorithm")


def test_token_alg_not_matching_an_rsa_server_key_is_bad_algorithm(app_conn, keys):
    priv, _ = keys.ec
    _, rsa_pub = keys.rsa                                   # ES256 token, RSA verification key
    err, new = _refused(app_conn, _mint(priv, algorithm="ES256"), rsa_pub)
    assert err.reason == "bad_algorithm"
    _assert_one_audit_row(new, "bad_algorithm")


def test_server_key_of_an_unsupported_curve_is_a_config_error(app_conn, keys):
    k = ec.generate_private_key(ec.SECP384R1())
    pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    priv, _ = keys.ec
    before = _audit_rows(app_conn)
    with pytest.raises(b0_auth.AuthConfigError):
        verify_token(_mint(priv, algorithm="ES256"), public_key=pub, audience=AUD, issuer=ISS,
                     audit_conn=app_conn)
    assert _audit_rows(app_conn) == before


def test_audit_row_is_under_the_sentinel_tenant_only(app_conn, keys):
    priv, pub = keys.rsa
    _refused(app_conn, _mint(priv, ttl_seconds=-60), pub)
    with connect.tenant_scope(app_conn, CLAIMED_TENANT):    # the claimed tenant sees nothing
        n = app_conn.execute("SELECT count(*) FROM phase_b.security_audit").fetchone()[0]
    assert n == 0


def test_module_exposes_the_refusal_type():
    assert issubclass(b0_auth.AuthRefused, Exception)


# ---------- owner deep review (4a): settings fail closed, HMAC of the claimed tenant ----------
def _config_refused(app_conn, caplog, token, **kw) -> b0_auth.AuthConfigError:
    """AuthConfigError, not AuthRefused, and no audit row."""
    before = _audit_rows(app_conn)
    with caplog.at_level("ERROR", logger="phase_b.flow.b0_auth"):
        with pytest.raises(b0_auth.AuthConfigError) as ei:
            verify_token(token, audit_conn=app_conn, **kw)
    assert not isinstance(ei.value, AuthRefused)
    assert _audit_rows(app_conn) == before
    return ei.value


def _unset_or_blank(monkeypatch, var: str, case: str) -> None:
    if case == "unset":
        monkeypatch.delenv(var, raising=False)
    else:
        monkeypatch.setenv(var, {"empty": "", "whitespace": " \t "}[case])


def test_audience_and_issuer_come_from_the_environment_when_omitted(app_conn, keys):
    priv, pub = keys.rsa
    user = verify_token(_mint(priv), public_key=pub, audit_conn=app_conn)
    assert user.tenant_id == CLAIMED_TENANT


@pytest.mark.parametrize("case", ["unset", "empty", "whitespace"])
@pytest.mark.parametrize("var", [AUD_ENV, ISS_ENV])
def test_unset_or_blank_audience_or_issuer_setting_is_a_config_error(
        app_conn, keys, caplog, monkeypatch, var, case):
    priv, pub = keys.rsa
    _unset_or_blank(monkeypatch, var, case)
    _config_refused(app_conn, caplog, _mint(priv), public_key=pub)
    assert f"auth config error: {var} unset or blank" in caplog.text
    # a bad token too: the configuration fault wins, still no audit row
    _config_refused(app_conn, caplog, "not-a-token", public_key=pub)


@pytest.mark.parametrize("value", ["", " ", "\t\n"])
@pytest.mark.parametrize("which", ["audience", "issuer"])
def test_explicit_blank_audience_or_issuer_is_a_config_error(app_conn, keys, caplog, which, value):
    priv, pub = keys.rsa
    # a token carrying the same blank value: PyJWT alone would accept a blank issuer
    token = _mint(priv, **{which: value})
    _config_refused(app_conn, caplog, token, public_key=pub,
                    **{"audience": AUD, "issuer": ISS, which: value})


@pytest.mark.parametrize("case", ["unset", "empty", "whitespace"])
def test_missing_audit_hmac_key_is_a_config_error(app_conn, keys, caplog, monkeypatch, case):
    priv, pub = keys.rsa
    _unset_or_blank(monkeypatch, HMAC_ENV, case)
    _config_refused(app_conn, caplog, _mint(priv), public_key=pub, audience=AUD, issuer=ISS)
    _config_refused(app_conn, caplog, _mint(priv, ttl_seconds=-60), public_key=pub,
                    audience=AUD, issuer=ISS)               # a refusal cannot be audited unkeyed
    assert f"auth config error: {HMAC_ENV} unset or blank" in caplog.text
    assert TEST_HMAC_KEY not in caplog.text


@pytest.mark.parametrize("which", ["good_token", "bad_token"])
def test_hmac_key_that_is_not_strict_utf8_is_a_config_error(app_conn, keys, caplog, monkeypatch,
                                                            which):
    priv, pub = keys.rsa
    bad_key = "abc\ud800def"                                  # lone surrogate, e.g. from the OS
    monkeypatch.setenv(HMAC_ENV, bad_key)
    token = _mint(priv) if which == "good_token" else "not-a-token"
    _config_refused(app_conn, caplog, token, public_key=pub, audience=AUD, issuer=ISS)
    assert f"auth config error: {HMAC_ENV} not valid UTF-8" in caplog.text
    assert "abc" not in caplog.text                           # name only, never the value


def test_audit_payload_stores_only_the_hmac_of_the_claimed_tenant(app_conn, keys):
    priv, pub = keys.rsa
    err, new = _refused(app_conn, _mint(priv, ttl_seconds=-60), pub)
    assert len(new) == 1
    payload = new[0][1]
    assert set(payload) == {"reason", "claimed_tenant_hmac"}
    assert payload["claimed_tenant_hmac"] == _hmac(CLAIMED_TENANT)
    dumped = json.dumps(payload)
    assert CLAIMED_TENANT not in dumped                                    # no plain tenant
    assert hashlib.sha256(CLAIMED_TENANT.encode()).hexdigest() not in dumped   # no plain sha256
    assert TEST_HMAC_KEY not in dumped                                     # no key


def test_claimed_tenant_hmac_depends_on_the_key(app_conn, keys, monkeypatch):
    priv, pub = keys.rsa
    token = _mint(priv, ttl_seconds=-60)
    _, first = _refused(app_conn, token, pub)
    monkeypatch.setenv(HMAC_ENV, TEST_HMAC_KEY + "-other")
    _, second = _refused(app_conn, token, pub)
    assert first[0][1]["claimed_tenant_hmac"] != second[0][1]["claimed_tenant_hmac"]
    assert second[0][1]["claimed_tenant_hmac"] == _hmac(CLAIMED_TENANT, TEST_HMAC_KEY + "-other")


def _attacker_headers(attacker_public_pem: str) -> dict:
    from jwt.algorithms import RSAAlgorithm
    jwk = json.loads(RSAAlgorithm.to_jwk(serialization.load_pem_public_key(
        attacker_public_pem.encode())))
    return {"kid": "kid_placeholder", "jwk": jwk, "jku": "https://jku.invalid/keys",
            "x5u": "https://x5u.invalid/cert"}


def test_token_with_embedded_key_headers_is_checked_only_against_the_server_key(app_conn, keys):
    attacker_priv, attacker_pub = keys.rsa_other
    _, server_pub = keys.rsa
    token = jwt.encode(_claims(), attacker_priv, algorithm="RS256",
                       headers=_attacker_headers(attacker_pub))
    err, new = _refused(app_conn, token, server_pub)
    assert err.reason == "bad_signature"
    _assert_one_audit_row(new, "bad_signature")


def test_kid_header_does_not_change_the_key_for_a_good_token(app_conn, keys):
    priv, pub = keys.rsa
    token = jwt.encode(_claims(), priv, algorithm="RS256", headers={"kid": "kid_placeholder"})
    assert verify_token(token, public_key=pub, audience=AUD, issuer=ISS,
                        audit_conn=app_conn).tenant_id == CLAIMED_TENANT


# ---------- owner (4a fail-open fixes): HMAC key length, tenant_id format ----------
HMAC_MIN_LOG = f"auth config error: {HMAC_ENV} shorter than the minimum length"


def test_hmac_key_minimum_is_a_named_setting_of_32_bytes():
    from phase_b import config
    assert config.AUDIT_HMAC_KEY_MIN_BYTES == 32


def test_every_test_hmac_key_meets_the_minimum():
    from phase_b import config
    for key in (TEST_HMAC_KEY, TEST_HMAC_KEY + "-other"):
        assert len(key.encode("utf-8")) >= config.AUDIT_HMAC_KEY_MIN_BYTES


# bytes are counted after strict UTF-8 encoding, not characters (documented choice)
_SHORT_KEYS = {"ascii_31": "k" * 31,
               "multibyte_31_bytes": "\u00e9" * 15 + "k"}        # 16 chars, 31 bytes
_OK_KEYS = {"ascii_32": "k" * 32,
            "multibyte_32_bytes": "\u00e9" * 16}                 # 16 chars (< 32), 32 bytes


@pytest.mark.parametrize("token_kind", ["good_token", "bad_token"])
@pytest.mark.parametrize("name", sorted(_SHORT_KEYS))
def test_hmac_key_below_32_bytes_is_a_config_error(app_conn, keys, caplog, monkeypatch, name,
                                                   token_kind):
    key = _SHORT_KEYS[name]
    assert len(key.encode("utf-8")) == 31
    priv, pub = keys.rsa
    monkeypatch.setenv(HMAC_ENV, key)
    token = _mint(priv) if token_kind == "good_token" else "not-a-token"
    _config_refused(app_conn, caplog, token, public_key=pub, audience=AUD, issuer=ISS)
    assert HMAC_MIN_LOG in caplog.text
    assert key not in caplog.text                              # name only, never the value


def test_short_hmac_key_is_checked_before_any_token_or_server_key(app_conn, caplog, monkeypatch):
    monkeypatch.setenv(HMAC_ENV, "k" * 31)
    _config_refused(app_conn, caplog, "\ud800.\ud800.\ud800", public_key="not a pem key",
                    audience=AUD, issuer=ISS)
    assert HMAC_MIN_LOG in caplog.text
    assert "verification key unusable" not in caplog.text


@pytest.mark.parametrize("name", sorted(_OK_KEYS))
def test_hmac_key_of_32_bytes_is_accepted(app_conn, keys, monkeypatch, name):
    key = _OK_KEYS[name]
    assert len(key.encode("utf-8")) == 32
    priv, pub = keys.rsa
    monkeypatch.setenv(HMAC_ENV, key)
    assert verify_token(_mint(priv), public_key=pub, audience=AUD, issuer=ISS,
                        audit_conn=app_conn).tenant_id == CLAIMED_TENANT
    err, new = _refused(app_conn, _mint(priv, ttl_seconds=-60), pub)
    assert err.reason == "expired" and len(new) == 1
    assert new[0][1]["claimed_tenant_hmac"] == _hmac(CLAIMED_TENANT, key)


def test_tenant_id_pattern_is_a_named_setting():
    from phase_b import config
    assert config.TENANT_ID_PATTERN == r"^[A-Za-z0-9_-]{1,64}$"


_BAD_TENANT_IDS = ["t:a", "a:b:c", ":", "a b", "a.b", "a/b", "a\\b", "a%b", "a'b", "a*b",
                   "\u00e9t", "t\uff11", "x" * 65]


@pytest.mark.parametrize("tenant", _BAD_TENANT_IDS)
def test_tenant_id_outside_the_pattern_is_refused_and_audited(app_conn, keys, tenant):
    priv, pub = keys.rsa
    err, new = _refused(app_conn, _mint(priv, tenant_id=tenant), pub)
    assert err.reason == "bad_tenant_id"
    assert len(new) == 1 and new[0][0] == "auth_refused"
    # exact payload: the reason and the keyed HMAC only, so the tenant id is never in clear
    assert new[0][1] == {"reason": "bad_tenant_id", "claimed_tenant_hmac": _hmac(tenant)}


@pytest.mark.parametrize("tenant", ["a", "Z", "0", "x" * 64, "A-b_9", "t4a_0123456789", "-", "_"])
def test_tenant_id_inside_the_pattern_is_accepted(app_conn, keys, tenant):
    priv, pub = keys.rsa
    before = _audit_rows(app_conn)
    user = verify_token(_mint(priv, tenant_id=tenant), public_key=pub, audience=AUD, issuer=ISS,
                        audit_conn=app_conn)
    assert user.tenant_id == tenant
    assert _audit_rows(app_conn) == before


@pytest.mark.parametrize("value", ["abc\n", "abc\r\n", "a" * 64 + "\n", ""])
def test_tenant_id_check_matches_the_whole_string(value):
    assert b0_auth._valid_tenant_id(value) is False


# ---------- B1 ----------
_BASE: dict[str, object] = {}


def _base(fx, pb_db):
    """One published world per fixture: the unchanged model plus a zero-grant role."""
    if fx.name not in _BASE:
        doc = w4.doc_of(fx)
        w4.m_role_none(doc, fx)
        _BASE[fx.name] = w4.publish_doc(fx, pb_db, doc)
    return _BASE[fx.name]


def _first_role(doc) -> dict:
    return h.tenant(doc)["roles"][0]


def _load(app_conn, world, *roles, attributes=None) -> LoadedContext:
    return load(app_conn, w4.user(world.tenant, *roles, attributes=attributes))


# ---------- 18 ----------
def test_b1_attaches_policy_hash(app_conn, fx, pb_db):
    world = _base(fx, pb_db)
    role = _first_role(world.doc)["name"]
    ctx = _load(app_conn, world, role)
    assert isinstance(ctx, LoadedContext)
    assert ctx.user.policy_hash is not None
    assert len(ctx.user.policy_hash) == 64 and int(ctx.user.policy_hash, 16) >= 0
    again = _load(app_conn, world, role)
    assert again.user.policy_hash == ctx.user.policy_hash          # stable for the same input
    raw = w4.user(world.tenant, role)
    assert ctx.user.policy_hash == policy_hash(ctx.tenant_id, ctx.model_version, ctx.manifest, raw)
    assert ctx.tenant_id == world.tenant and ctx.model_version == world.version
    assert ctx.user.roles == [role] and ctx.session_turns == []
    assert ctx.allowed_views and set(ctx.settings) >= {"calendar", "timezone", "locale"}


def test_policy_hash_changes_with_roles_attributes_views_deny_and_blocks(fx):
    doc = w4.doc_of(fx)
    role = _first_role(doc)["name"]
    second = h.tenant(doc)["roles"][1]["name"]
    measure = w4.measure_id(fx)

    def hash_of(d, *roles, attributes=None, version=1, tenant="t_hash"):
        d = h.clone(d)                       # parsed models are cached by identity
        return policy_hash(tenant, version, d, w4.user(tenant, *roles, attributes=attributes))

    base = hash_of(doc, role)
    assert len(base) == 64
    assert hash_of(doc, role) == base                               # stable
    assert hash_of(doc, role, attributes={"a": ["1"], "b": ["2"]}) == \
        hash_of(doc, role, attributes={"b": ["2"], "a": ["1"]})     # order of keys is irrelevant
    assert hash_of(doc, role, second) == hash_of(doc, second, role)  # order of roles too
    u = w4.user("t_hash", role)
    assert policy_hash("t_hash", 1, doc, u) == policy_hash(
        "t_hash", 1, doc, u.model_copy(update={"policy_hash": "f" * 64}))   # input hash is ignored

    changed = {
        "other_roles": hash_of(doc, role, second),
        "attribute": hash_of(doc, role, attributes={"attr_a": ["v1"]}),
        "tenant": hash_of(doc, role, tenant="t_hash_2"),
        "version": hash_of(doc, role, version=2),
    }

    def variant(mutate):
        d = h.clone(doc)
        mutate(_first_role(d), d)
        return hash_of(d, role)

    def views_none(r, d): r["allowed_views"] = []
    def block(r, d): r["column_blocks"] = [measure]
    def deny(r, d): r["deny_rules"] = [w4.grant(fx, r["name"], "eq", ["value_zzz"])]
    def grant(r, d): h.tenant(d)["row_grants"].append(w4.grant(fx, r["name"], "in", ["value_zzz"]))
    changed["allowed_views"] = variant(views_none)
    changed["column_block"] = variant(block)
    changed["deny_rule"] = variant(deny)
    changed["row_grant"] = variant(grant)
    for what, value in changed.items():
        assert value != base, what
    assert len(set(changed.values())) == len(changed)               # and each differs from the others


# ---------- 19 ----------
def test_b1_loads_latest_version(app_conn, fx, pb_db):
    d1 = w4.doc_of(fx)
    first_tz = h.tenant(d1)["calendar"]["timezone"]
    v1 = w4.publish_doc(fx, pb_db, d1)
    d2 = h.clone(d1)
    new_tz = "Etc/GMT-5" if first_tz != "Etc/GMT-5" else "Etc/GMT-6"
    h.tenant(d2)["calendar"]["timezone"] = new_tz
    role = _first_role(d1)["name"]
    only_v1 = _load(app_conn, v1, role)
    assert only_v1.model_version == v1.version and only_v1.settings["timezone"] == first_tz
    v2 = w4.publish_doc(fx, pb_db, d2, tenant=v1.tenant)
    assert v2.version == v1.version + 1
    assert _load(app_conn, v2, role).model_version == v1.version    # not released yet: still v1
    w4.release_version(pb_db, v1.tenant, v1.version, v2.version)
    ctx = _load(app_conn, v2, role)
    assert ctx.model_version == v2.version                          # the latest released, not v1
    assert ctx.settings["timezone"] == new_tz
    assert ctx.settings["calendar"] and ctx.settings["locale"]


def _raw_tenant(manifest: dict) -> dict:
    for e in manifest["nonportable_extensions"]:
        if e["vendor_name"] == "CEPHEI":
            return e["data"]["tenant"]
    raise AssertionError("no CEPHEI extension")


def test_b1_settings_carry_the_full_raw_calendar_block(app_conn, fx, pb_db):
    world = _base(fx, pb_db)
    raw = _raw_tenant(world.manifest)
    ctx = _load(app_conn, world, _first_role(world.doc)["name"])
    assert set(raw["calendar"]) == {"type", "fiscal_year_start_month", "fiscal_year_label",
                                    "week_start", "timezone"}       # the fixtures are complete
    assert ctx.settings["calendar"] == raw["calendar"]
    assert ctx.settings["timezone"] == raw["calendar"]["timezone"]
    assert ctx.settings["locale"] == raw["locale"]


@pytest.mark.parametrize("block", [{}, {"type": "fiscal_month", "fiscal_year_start_month": 4}])
def test_b1_settings_omit_calendar_keys_missing_from_the_manifest(app_conn, fx, pb_db, block):
    doc = w4.doc_of(fx)
    h.tenant(doc)["calendar"] = dict(block)                 # explicit keys only; no timezone
    world = w4.publish_doc(fx, pb_db, doc)
    ctx = _load(app_conn, world, _first_role(doc)["name"])
    assert ctx.settings["calendar"] == block                # no gregorian / UTC defaults added
    assert "timezone" not in ctx.settings


def test_b1_refuses_a_tenant_without_a_published_model(app_conn):
    with pytest.raises(LoadRefused) as ei:
        load(app_conn, w4.user("t4a_never_published", "role_x"))
    assert ei.value.reason == "no_published_model"


# ---------- sessions are bound to (tenant, user) ----------
def _write_turn(app_conn, tenant, user_id, session_id, turn_id, payload):
    from psycopg.types.json import Jsonb
    with connect.tenant_scope(app_conn, tenant):
        app_conn.execute(
            "INSERT INTO phase_b.session_turns (tenant_id, turn_id, session_id, user_id, payload) "
            "VALUES (%s, %s, %s, %s, %s)", (tenant, turn_id, session_id, user_id, Jsonb(payload)))


def test_session_turns_are_bound_to_the_user(app_conn, fx, pb_db):
    world = _base(fx, pb_db)
    role = _first_role(world.doc)["name"]
    sid = f"sess_{world.tenant}"
    _write_turn(app_conn, world.tenant, "user_A", sid, f"{sid}_1", {"q": "one"})
    _write_turn(app_conn, world.tenant, "user_A", sid, f"{sid}_2", {"q": "two"})

    def as_user(uid):
        u = UserContext(tenant_id=world.tenant, user_id=uid, roles=[role])
        return load(app_conn, u, session_id=sid)

    assert as_user("user_A").session_turns == [{"q": "one"}, {"q": "two"}]
    assert as_user("user_B").session_turns == []        # same tenant, same session id, other user


def test_migration_005_user_id_column_is_not_null(admin_conn):
    row = admin_conn.execute(
        "SELECT is_nullable, data_type FROM information_schema.columns "
        "WHERE table_schema = 'phase_b' AND table_name = 'session_turns' "
        "AND column_name = 'user_id'").fetchone()
    assert row == ("NO", "text")
    assert admin_conn.execute(
        "SELECT 1 FROM phase_b.schema_migrations WHERE version = '005_session_user'").fetchone()
    assert admin_conn.execute(
        "SELECT relforcerowsecurity FROM pg_class WHERE oid = 'phase_b.session_turns'::regclass"
    ).fetchone()[0] is True


# ---------- 20 ----------
def test_b1_refuses_zero_grant_roles(app_conn, fx, pb_db):
    world = _base(fx, pb_db)
    # owner 19 Dec 2026 (amendment 6): a grants role with no row grant entry keeps its views (governed
    # datasets are DENIED by the resolver / rls); only zero (known) roles are refused (L9)
    no_entry = _load(app_conn, world, w4.ROLE_NONE)
    assert no_entry.allowed_views == set(policy.get_model(no_entry.manifest).views)
    with pytest.raises(LoadRefused) as ei:
        _load(app_conn, world)                                       # zero roles
    assert ei.value.reason == "zero_grant_roles"
    with pytest.raises(LoadRefused) as ei:
        _load(app_conn, world, "role_not_in_the_model")              # fail closed
    assert ei.value.reason == "zero_grant_roles"
    ok = _load(app_conn, world, _first_role(world.doc)["name"])      # a usable role still loads
    assert ok.allowed_views
