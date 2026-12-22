"""Parts of a question that are not built and must be refused loudly, never ignored (owner decisions, 19 Dec 2026).
What is built is in ONE place, the capability table (engine/capabilities.py); this module only asks it:
- `deferred_code`: a part that no path can do. The cross-view dispatch asks it for every side, before the case is known.
- `single_view_code`: all that a query on one view cannot do. CubeEngine.compile asks it, before any Cube request.
- `cross_view_code`: all that a joined result cannot do or would drop (REQ-1)."""
from __future__ import annotations

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine import capabilities


def deferred_code(ir: IRv1, manifest: dict, dialect: str = "postgres") -> str | None:
    return capabilities.refusal(ir, None, manifest, dialect, paths=capabilities.PATHS)


def single_view_code(ir: IRv1, manifest: dict, dialect: str = "postgres") -> str | None:
    return capabilities.refusal(ir, None, manifest, dialect)


def cross_view_code(ir: IRv1, combine: CrossFactCombine, manifest: dict, dialect: str, case: int, *,
                    card: bool) -> str | None:
    """Case 2 joins the rows; cases 1 and 3 give one total for each side. `card`: the totals are all the user sees, so
    a limit or an order on a grouped side is lost; another caller may run that breakdown itself."""
    if case == 2:
        return capabilities.refusal(ir, combine, manifest, dialect, paths=("cross_rows",))
    if not card:
        ir = ir.model_copy(update={"limit": None, "order_by": []})
    return capabilities.refusal(ir, combine, manifest, dialect, paths=("cross_totals",))
