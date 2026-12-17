"""Per-fixture facts the tests need to build bad variants of a model. Synthetic names only."""
from __future__ import annotations

META = {
    "alpha": {
        "fact": "events_a", "measure": "measure_a", "grain_col": "event_id",
        "nonunique_cols": ["seg_id"],
        "fact_table": "wh_a.events_a",
        # a measure id of the first view, and a dimension id that is not a measure
        "view": "view_a", "dimension_member": "segments_a.seg_name",
        # low-overlap join: text column vs text column with disjoint values
        "bad_overlap": ("events_a", "region_code", "segments_a", "seg_name"),
        # fan-out: declared many-to-one, but the "to" side repeats the key
        "fan_out": ("events_a", "event_id", "event_items_a", "event_id", "wh_a.event_items_a"),
        # shared dimension id on an integer and a text dimension
        "int_dim": ("events_a", "seg_id"), "text_dim": ("segments_a", "seg_name"),
        "pii_dim": ("segments_a", "seg_name"),
        "extra_table": ["wh_a", "sites_a"], "extra_col": "area",
        "governed": "events_a", "sequence": "wh_a.seq_a", "null_key_col": "ref_a", "null_pk": ("segments_a", "tier"),
        "partial_join": ("events_a", "site_id", "segments_a", "seg_id"),
        "one_to_one": ("segments_a", "seg_id"), "composite": ("events_a", ["event_id", "date_a"]),
        "nonunique_composite": ["seg_id", "site_id"], "composite_table": "wh_a.events_a",
    },
    "beta": {
        "fact": "flows_b", "measure": "measure_d", "grain_col": "flow_id",
        "nonunique_cols": ["entity_key"],
        "fact_table": "wh_b.flows_b",
        "view": "view_b", "dimension_member": "entities_b.entity_label",
        "bad_overlap": ("flows_b", "channel_b", "entities_b", "entity_label"),
        "fan_out": ("flows_b", "flow_id", "flow_lines_b", "flow_id", "wh_b.flow_lines_b"),
        "int_dim": ("flows_b", "entity_key"), "text_dim": ("flows_b", "channel_b"),
        "pii_dim": ("entities_b", "entity_label"),
        "extra_table": ["wh_b", "entities_b"], "extra_col": "entity_kind",
        "governed": "ledger_b", "sequence": "wh_b.seq_b", "null_key_col": "ref_b", "null_pk": ("entities_b", "entity_kind"),
        "partial_join": ("flows_b", "units_b", "entities_b", "entity_key"),
        "one_to_one": ("entities_b", "entity_key"), "composite": ("flows_b", ["flow_id", "date_b"]),
        "nonunique_composite": ["entity_key", "channel_b"], "composite_table": "wh_b.flows_b",
    },
}
