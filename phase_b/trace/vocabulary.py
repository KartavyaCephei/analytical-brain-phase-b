"""Trace codes from declared contracts and the modules that emit fixed codes.

The source scanner lives in tests/test_v11_trace_vocabulary.py. Product requests do not parse Python.
"""
from __future__ import annotations
from typing import get_args
from phase_b.contracts.plan import NotCoveredReason, Route
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.flow.b7_validate import CONTRACT_HELP, Status as ValidationStatus
from phase_b.engine import capabilities
from phase_b.gateway.turn_counter import CAP_CODE
from phase_b.s1.measure_shapes import REFUSAL_CODE

# Literal codes emitted by each subsystem without a public typed declaration.
FLOW_CODES = frozenset('''invalid_output adapter_error tool_budget_exceeded missing_tenant_setting
no_published_model zero_grant_roles value_no_match combine_not_on_data
auth_config
side_index_out_of_range side_indices_not_unique distinct_values_wrong_route
distinct_values_not_a_dimension explain_members_wrong_route explain_members_missing
clarify_options_wrong_route clarify_patch_invalid not_covered_reason_wrong_route
filter_on_measure shared_dimensions_mismatch default_kpi_not_a_measure
invalid_clarify_state consume_failed expired already_used unknown_option
invalid_option_patch restart free_text refused run_option cache_miss
number_check check_failed_narrative check_failed_headline check_failed_summary llm_error no_text timeout too_long
unknown_marker unfinished_sentence cause_not_known
share_denominator_missing rank_partition_not_supported rank_by_not_in_rows
rows_truncated periods_differ one_side_only uneven_buckets change_of_first_measure between_reversed no_allowed_members internal_error
invalid_time_range compare_needs_time_range compare_needs_periods
unknown_scale raw_id_mismatch invalid_number_format direction_sign_conflict number_not_in_card
raw_id number_in_unknown_word unknown_identifier number_not_in_facts number_of_another_fact comparison_not_in_facts raw_name text_too_long
rank_or_share group_filter invalid_plan no_period no_such_filter no_such_rule
dimension_not_allowed dimension_excluded
rerank_timeout rerank_unavailable rerank_failed search_weak_whole_catalog'''.split())
ENGINE_CODES = frozenset('''sec3_check_failed policy_predicate_missing warehouse_query_failed
crossview_stitch_failed semi_additive_needs_a_time_dimension sql_check_parse_failed
policy_filter_not_checkable parameter_out_of_range not_two_values
governed_table_outside_a_checked_scope dataset_without_policy
governed_table_in_non_select shared_dimension_type_mismatch
join_check_failed translate_gate_failed time_zone_not_supported
rank_partition_unknown rank_by_unknown crossview_gateway_form_failed order_by_conflict
order_by_unknown crossview_side_sql_failed sec3_policy_conflict model_not_registered
semi_additive_needs_an_ir semi_additive_mixed_with_other_measures
semi_additive_mixed_rules_or_datasets semi_additive_time_dimension_of_another_dataset
semi_additive_cube_body_has_with semi_additive_time_column_missing
semi_additive_time_dimension_mismatch semi_additive_cube_body_unparsable
semi_additive_entity_key_not_in_view policy_column_not_a_field dataset_not_reachable rule_sql_not_built'''.split())
GATEWAY_CODES = frozenset('''empty_sql comment_not_allowed forbidden_function
limit_not_applicable set_operation_order_by load_window load_window_invalid
warehouse_connect_failed fabric_settings_missing fabric_settings_invalid
fabric_connect_failed fabric_query_failed statement_timeout not_read_only read_only_violation'''.split())
LOADER_CODES = frozenset('''accepted_repeated_rows_changed accepted_rows_without_grain_key
cephei_ext_invalid cephei_ext_missing deny_rule_role_mismatch
deny_rule_without_values direction_mismatch duplicate_name expression_sql_missing
guard_column_not_found grain_key_mismatch grain_key_null grain_keys_not_unique grain_keys_required
ident_mismatch member_not_found missing_tenant qualified_column_in_expression
sql_parse_failed string_source_not_supported tenant_mismatch unauthorized
view_dataset_not_reachable zero_roles
glossary_term_repeated rule_name_repeated level_repeated level_on_personal_data
value_meaning_on_personal_data value_meaning_repeated value_meaning_mismatch
benchmark_repeated benchmark_unit_mismatch measure_date_not_in_view
rule_kind_not_supported rule_period_required period_invalid period_not_closed
measure_shows_personal_data personal_data_not_allowed_here
publish_blocked join_type_inner_undecided measure_check_failed join_key_check_timeout
value_meaning_empty value_meaning_character value_meaning_wrong_type value_meaning_on_key
rule_measure_not_supported rule_value_invalid rule_members_apart benchmark_limits_reversed'''.split())
FLOW_CODES = FLOW_CODES | {"judging_word"}        # step 9 (BEN-3): a judging word that no fact of code gave
LOADER_CODES = LOADER_CODES | frozenset('''deferred_feature:retail_calendar
deferred_feature:k_anonymity deferred_feature:max_bytes_scanned
deferred_feature:entitlement_rls deferred_feature:pii_mask
deferred_feature:column_mask'''.split())
LOADER_CODES = LOADER_CODES | {"deferred_feature:semi_additive_first",
                             "deferred_feature:semi_additive_avg"}
# phase_b/offline: the plan runner of the replay and of the confirmed numbers (task 2)
OFFLINE_CODES = frozenset('''no_stored_plan version_not_loaded no_full_access_role stored_plan_invalid
route_not_data compare_baseline_missing result_truncated value_ambiguous cube_start_failed
path_not_in_a_client_folder out_is_not_a_file_in_a_folder file_not_readable file_not_yaml file_not_a_list
record_invalid tolerance_invalid stored_record_invalid number_unknown report_not_written member_not_found
result_not_one_value small_group_hidden value_out_of_range date_split_not_supported'''.split())

# new UI (spec block EF 2.2, PAGE): codes of the API and of the page load checks
UI_CODES = frozenset('''unauthorized no_access verdict_refused invalid_clarify_state not_found conflict invalid_request
limit_reached server_misconfigured no_published_model internal_error not_pinnable
personal_data_not_allowed_here'''.split())

ALL_CODES = frozenset(set(get_args(NotCoveredReason)) | FLOW_CODES | ENGINE_CODES |
    GATEWAY_CODES | OFFLINE_CODES | LOADER_CODES | UI_CODES | {CAP_CODE, REFUSAL_CODE} |
    set(capabilities.REFUSALS) | set(CONTRACT_HELP) |
    {'pass', 'fail', 'skipped', 'no_text', 'error', 'cancelled', 'policy_denied', 'schema_drift', 'not_covered', 'unknown_view',
    'no_view', 'no_grant_with_values',
    # phase_b/rca/loop.py and phase_b/rca/tools.py partial stop reasons.
    'max_wall_clock_seconds', 'max_tool_steps', 'max_llm_calls',
    'max_tokens', 'tool_refused', 'statement_cap_exceeded'})
ALL_STATUSES = frozenset(set(get_args(AnswerCard.model_fields['status'].annotation)) |
    set(get_args(QueryRun.model_fields['status'].annotation)) | set(get_args(ValidationStatus)) |
    {'pass', 'fail', 'skipped', 'no_text'})
ALL_ROUTES = frozenset(get_args(Route))
