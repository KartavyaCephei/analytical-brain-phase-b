"""B2 / B3 contracts (spec 3.1, 5.2)."""
from __future__ import annotations

from phase_b.contracts.base import Contract


class Normalized(Contract):
    """Output of B2. `text` keeps the whole question (NFKC, whitespace collapsed).
    `code_tokens` are whole tokens that hold a digit or a separator, exactly as typed.
    `script_ok` is False when the question is mainly non-Latin script."""
    text: str
    code_tokens: list[str]
    script_ok: bool


class PackMember(Contract):
    member_id: str
    kind: str                       # measure | dimension | time_dimension | key
    view: str | None = None
    score: float = 0.0              # RRF score (orders only); 0 for whole-catalog / hop members
    sources: list[str] = []         # vector | fts | exact | whole_catalog | hop | session


class ContextPack(Contract):
    """Output of B3.
    members: policy-allowed members, best first. values: S2 value hits (dimension_id, value,
    start, end). examples: approved S3 entries. views: views of the chosen members.
    whole_catalog: small-catalog rule applied (cosine gate skipped). top_cosine: best raw
    cosine of the vector search, or None. not_covered / reason: set when B3 refuses.
    signals: per member which lists hit it and at which rank, plus top_cosine (trace)."""
    members: list[PackMember] = []
    values: list[dict] = []
    examples: list[dict] = []
    views: list[str] = []
    whole_catalog: bool = False
    top_cosine: float | None = None
    not_covered: bool = False
    reason: str | None = None
    signals: dict = {}
