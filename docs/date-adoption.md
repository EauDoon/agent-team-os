# Adopt a rehearsed date after the baseline changes

A fork can hold a checked deadline while another operator updates the baseline. Select the task and the revision containing the date. The planner compares its original, proposed and current values, then rebuilds the joint schedule using the destination's current recorded work, workers, outages, exceptions, dependencies and peer deadlines. Only the selected date can transfer.

## Follow a pinned proposal

Run these commands in a checkout or extracted kit with a new local database. They reproduce the [2.4 extension example](deadline-extension.md), then make an independent baseline change.

```sh
python3 scripts/planner.py review.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Start package review"
python3 scripts/planner.py review.sqlite effort build 2 --expect 1 --actor lead --reason "Two build waves"
python3 scripts/planner.py review.sqlite deadline approval 1 --expect 2 --actor lead --reason "Fixed approval"
python3 scripts/planner.py review.sqlite deadline build 6 --expect 3 --actor lead --reason "Scheduled build"
python3 scripts/planner.py review.sqlite deadline review 2 --expect 4 --actor lead --reason "Requested review"
python3 scripts/planner.py review.sqlite deadline-extension review --latest 6 --revision 5
python3 scripts/planner.py review.sqlite fork proposal --revision 5 --actor lead --reason "Rehearse the date"
python3 scripts/planner.py review.sqlite --scenario proposal deadline review 3 --expect 1 --actor lead --reason "Allow one more wave"
python3 scripts/planner.py review.sqlite --scenario proposal restore 1 --expect 2 --actor lead --reason "Close rehearsal"
python3 scripts/planner.py review.sqlite deadline build 5 --expect 5 --actor reviewer --reason "Build must finish at five"
python3 scripts/planner.py review.sqlite review-date proposal review --source-revision 2 --revision 6
python3 scripts/planner.py review.sqlite adopt-date proposal review --source-revision 2 --expect 6 --actor reviewer --reason "Adopt rehearsed date and preserve the new build date"
python3 scripts/planner.py review.sqlite history --limit 1
```

The read-only review returns `ready`. Approval occupies wave 1, criteria 2, review 3 and build 4–5. The checked witness lists all three due finishes. Baseline revision 7 changes review from 2 to 3 and retains build at 5. Proposal revision 2 stays selectable after its head was restored. A pin deliberately selects that earlier content. Check with the proposal owner if its present approval matters.

The new history entry records the ordinary `deadline` operation with `detail.decision` equal to `adopt-date`. It records the task, three dates, base revision, selected source revision and snapshot digest, checked destination revision, operator, reason and witness digest. Replay the read-only command with those revisions to inspect the actual schedule. Digests guard content comparisons. Operator identities and the local database's provenance depend on whoever controls the file.

## Decline a proposal that became infeasible

Continue on a separate branch of the exercise by restoring the immediately preceding baseline revision, then increasing approval effort. The example's restore is safe because there have been no intervening edits.

```sh
python3 scripts/planner.py review.sqlite restore 6 --expect 7 --actor reviewer --reason "Return to pre-adoption state"
python3 scripts/planner.py review.sqlite effort approval 2 --expect 8 --actor lead --reason "Approval needs two worker-waves"
python3 scripts/planner.py review.sqlite review-date proposal review --source-revision 2 --revision 9
```

The result is `infeasible`. Two waves of approval cannot fit before its wave-1 deadline. A subsequent `adopt-date` with `--expect 9` refuses the change. If later decisions followed a successful adoption, use the normal guarded `deadline` command to reverse only the selected date, preserving intervening work. Review feasibility before recording a reversal.

## Interpret the decision

| Result | Operator action |
| --- | --- |
| `ready` | Examine the candidate’s `deadline_check.baseline.witness`. Supply the reviewed destination revision as `--expect` to adopt. Adoption repeats the check within the write transaction. |
| `date_conflict` | The destination's date differs from both the fork origin and the proposal, including an independently cleared date. Review the competing decisions. |
| `already_matches` | The two dates coincide. This is a no-op and says nothing about who set the date or whether today's schedule is feasible. |
| `no_revised_date` | The selected fork revision must revise an existing due date to a different positive wave. Additions, removals and unchanged dates are outside this workflow. |
| `source_target_settled`, `destination_target_settled` | An accepted output or recorded completion has timing evidence. Keep its historical deadline. |
| `infeasible`, `unknown` | Inspect the returned certificate, operator gates or search limit. Only a checked feasible schedule permits adoption. |

Each review uses a direct child of the destination and verifies its initial snapshot against the recorded parent revision. A destination revision before the fork point is outside that history. The three-way comparison checks the net date at the selected revisions. Other proposal edits are omitted, including resources or peer-date concessions. A match on the fork is insufficient evidence for the destination. Unrelated undated work can be deferred under the [deadline model](deadline-check.md). The operation records an internal planning decision. External approvals, calendars and staffing remain with their owners.
