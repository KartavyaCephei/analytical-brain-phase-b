"""One place for the HowMade disclosure constants (owner decision 19 Dec 2026): the response contract has no field
for them, so they live in `HowMade.definitions` under the key `disclosure:<n>`. Producers write
`QueryRun.derived_labels["note:<code>"] = <detail>`; B14 turns them into plain sentences. Users and UIs must use
`shown` / `public_definitions`, never the raw keys."""
from __future__ import annotations

from phase_b.contracts.response import HowMade
from phase_b.engine import capabilities

NOTE = "note:"                 # key prefix on QueryRun.derived_labels (producer -> B14)
SIDE_IR = "side_ir:"          # key prefix on the cross run: the IR (JSON) of each further side of a combine card
DISCLOSURE = "disclosure:"     # key prefix in HowMade.definitions (B14 -> response); never shown to a user

TEXTS = {
    "filter_dropped": "{v} was not found and was left out",
    "remainder": "The remainder row is the sum of the dropped rows",
    "latest_snapshot": "Snapshot date used: {v}",
    "duplicate_chart": "A duplicate chart was dropped",
    "default_time_range": "Default time range applied: {v}",
    "all_time_default": "No date was given, so all time was used",
    "default_filters": "Default filters applied: {v}",
    "total_before_group_filter": "The total was taken before the filter on the value, so it includes the groups that "
                                 "are not shown",
    "rows_truncated": "Only the first {v} rows are shown; the data has more",
    "default_measure": "Your words fit more than one measure, so the approved default was used: {v}",
}
# REQ-2: the sentence of each refusal code, from the capability table
NOT_SUPPORTED = capabilities.SENTENCES
HIDDEN_DEFAULT_FILTER = "A default filter set by your administrator was applied"
GRAIN_TEXT = "includes {n} rows that share a grain key with another row, kept as stored"
MIXED_TEXT = "this view includes data you do not have access to"


def shown(how: HowMade | None) -> list[str]:
    """The disclosure sentences of a card, in order."""
    if how is None:
        return []
    return [v for k, v in how.definitions.items() if k.startswith(DISCLOSURE)]


def public_definitions(how: HowMade | None) -> dict[str, str]:
    """The metric definitions without the disclosure entries (what a UI lists under 'definitions')."""
    return {k: v for k, v in (how.definitions if how else {}).items() if not k.startswith(DISCLOSURE)}
