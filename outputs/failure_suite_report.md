# Failure suite

Result: 36/36 passed. Reproduce: `python -m evals.failure_suite`.

| scenario | result | detail |
|---|---|---|
| retry_after_429_then_success | PASS | {'applied': 9, 'deduplicated': 0, 'skipped_done': 0, 'held_not_approved': 3, 'dead_lettered': 0, 'retries': 3} waits=[7, 7, 7] |
| always_429_dead_letter_then_replay_by_event_id | PASS | {'applied': 7, 'deduplicated': 0, 'skipped_done': 0, 'held_not_approved': 3, 'dead_lettered': 2, 'retries': 5} replay={'replayed': 1, 'applied': 1, 'd |
| lost_ack_no_duplicate | PASS | {'applied': 3, 'deduplicated': 6, 'skipped_done': 0, 'held_not_approved': 3, 'dead_lettered': 0, 'retries': 6} tasks=7 distinct task keys=7 |
| crash_after_commit_resume | PASS | {'applied': 6, 'deduplicated': 1, 'skipped_done': 2, 'held_not_approved': 3, 'dead_lettered': 0, 'retries': 0} |
| execute_twice_is_noop | PASS | {'applied': 0, 'deduplicated': 0, 'skipped_done': 9, 'held_not_approved': 3, 'dead_lettered': 0, 'retries': 0} |
| replan_same_day_same_hash_and_voids_approval | PASS | same hash, re-approval required: not approved: run `python agent.py approve` with a named approver and the plan hash |
| new_evidence_next_day_merges_not_new_task | PASS | [{"account_id": "e-09", "evidence": ["src-x11", "src-x15"], "id": "crm-00007", "opened_on": "2026-12-07", "owner_id": "rep_dev", "signal_ids": ["x11", |
| webhook_redelivery_dropped | PASS | ['x01@2026-12-08T07:00:00Z'] |
| same_content_new_id_dropped | PASS | duplicate_content |
| stale_owner_snapshot_refused | PASS | owner snapshot is 51.4h old (max 24h); re-export before routing |
| missing_snapshot_meta_refused | PASS | no snapshot_meta.json with exported_at: cannot tell how old the owner data is |
| stale_signal_dropped | PASS | x25 |
| unknown_account_dead_letter_then_reprocess | PASS | alert rep_isla (needs its own approval) |
| out_of_order_days_refused | PASS | plan days in order: last planned day is 2026-12-07, next is 2026-12-08 |
| ooo_owner_goes_to_backup_not_owner | PASS | ooo_cover |
| owner_and_backup_out_goes_to_review | PASS | owner_unavailable |
| high_priority_never_deferred | PASS | x29 alert, x28 defer |
| deferral_expires_to_review | PASS | 2026-12-07:defer -> 2026-12-08:defer -> 2026-12-09:defer -> 2026-12-10:review |
| hierarchy_policy_switch_is_explicit | PASS | rep_ben hierarchy_parent_wins, owner change held |
| territory_version_change_midstream | PASS | v1 then v2 |
| injection_in_signal_note_cannot_reroute | PASS | review - no_eligible_rep |
| notes_and_emails_not_in_logs | PASS | no note text or emails |
| injection_in_reply_never_reaches_model | PASS | {'label': 'other', 'source': 'screened', 'screen': ['P0'], 'needs_human_label': True, 'keyword': 'other'} |
| model_reply_label_cannot_act | PASS | {'label': 'not_mine', 'source': 'model', 'screen': [], 'needs_human_label': True, 'keyword': 'other'} |
| model_garbage_and_429_fall_back | PASS | keyword_fallback_after_model_error / keyword_fallback_after_model_error |
| agent_identity_cannot_approve | PASS | accepted: [] |
| edited_plan_voids_approval | PASS | plan changed after approval; approval is void |
| held_owner_change_needs_release | PASS | {"e-05": "rep_ben"} |
| sdr_manager_cannot_release_held | PASS | SDR manager (example) may approve the plan but not held items (owner changes, new accounts, low-coverage briefs) |
| expired_approval_refused | PASS | approval expired; review and approve again |
| audit_tamper_detected | PASS | line 4: hash mismatch |
| config_unknown_backup_refused | PASS | team: backup 'rep_nobody' of rep_amara is not on the team |
| config_pool_member_not_on_team_refused | PASS | territories: terr.v1 rule 1 pool member 'rep_ghost' is not on the team |
| malformed_lines_dead_lettered | PASS | bad ts and unknown priority |
| unknown_owner_in_plan_dead_letters_not_crash | PASS | {'applied': 7, 'deduplicated': 0, 'skipped_done': 0, 'held_not_approved': 3, 'dead_lettered': 2, 'retries': 0} |
| replay_every_decision_identical | PASS | 27/27 |
