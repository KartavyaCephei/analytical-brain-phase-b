"""Step 4b B5 test helpers: a test-only role-playing variant of each synthetic fixture model and
a loaded context for clarify-state tests. Synthetic names only. Variants are clones; the fixture
generators and model.yaml files are never edited."""
from __future__ import annotations

from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b1_load
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w

ROLE_GROUP = "dim_role_t"       # test-only shared dimension id of the role-playing group
ROLE_SUFFIX = "_r2"             # name suffix of the second role (same column, second role)
ROLE_BLOCK = "role_rp_blk"      # test-only all_rows role that blocks one role dimension


def _suffix(k: int) -> str:
    return ROLE_SUFFIX if k == 2 else f"_r{k}"


def role_ids(fx, n: int = 2) -> list[str]:
    """Dimension ids of the n roles of the role-playing variant (first = the original field)."""
    ds, col = w.TEXT_DIM[fx.name]
    return [f"{ds}.{col}"] + [f"{ds}.{col}{_suffix(k)}" for k in range(2, n + 1)]


def role_pair(fx) -> tuple[str, str]:
    """(first role, second role) dimension ids of the role-playing variant."""
    first, second = role_ids(fx, 2)
    return first, second


def m_role_pair(doc: dict, fx, *, primary: str | None = None, n: int = 2) -> None:
    """Make the text dimension of the fact dataset and n-1 more roles of the same column a
    role-playing group (same shared dimension id, all in the fixture view). `primary` is None
    (no primary role) or one of the member ids (marked `is_primary_role`)."""
    ds, col = w.TEXT_DIM[fx.name]
    ids = role_ids(fx, n)
    dataset = h.dataset(doc, ds)
    original = h.field(doc, ds, col)
    fields = [original]
    for k in range(2, n + 1):
        clone = h.clone(original)
        clone["name"] = f"{col}{_suffix(k)}"
        dataset["fields"].append(clone)
        fields.append(clone)
    for mid, field in zip(ids, fields):
        ext = h.ext_data(field).setdefault("dimension", {})
        ext["shared_dimension_id"] = ROLE_GROUP
        ext["is_primary_role"] = mid == primary
    view = next(v for v in h.views(doc) if v["name"] == fx.meta["view"])
    view["dimensions"].extend(ids[1:])


def m_block_role(doc: dict, member: str) -> None:
    """Add the all_rows role ROLE_BLOCK with a column block on `member`."""
    h.tenant(doc)["roles"].append({"name": ROLE_BLOCK, "access_scope": "all_rows",
                                   "column_blocks": [member]})


def role_pair_doc(fx, *, primary: str | None = None, n: int = 2,
                  blocked: str | None = None) -> dict:
    doc = w.doc_of(fx)
    m_role_pair(doc, fx, primary=primary, n=n)
    if blocked is not None:
        m_block_role(doc, blocked)
    return doc


def user(tenant: str, fx, user_id: str = "user_1", attributes=None,
         extra_roles: tuple[str, ...] = ()) -> UserContext:
    return UserContext(tenant_id=tenant, user_id=user_id,
                       roles=[w.ALL_ROWS_ROLE[fx.name], *extra_roles],
                       attributes=attributes or {})


def load_ctx(pb_db: str, u: UserContext) -> b1_load.LoadedContext:
    conn = connect.connect_app(pb_db)
    try:
        return b1_load.load(conn, u)
    finally:
        conn.close()
