# Forecast from observed work

Use a dated work report when an operator knows how much effort has been spent and can estimate what remains. In a fresh workspace, the forecast starts at wave one. After a report through wave N, forecasts start at N + 1. Deadlines and outages keep their original calendar positions.

## From estimate to acceptance

From the package root, create a disposable workspace and model a three-wave build due at wave four.

```sh
python3 scripts/planner.py team.sqlite init templates/routing-plan.json --actor operator --reason "Import the reviewed routing plan"
python3 scripts/planner.py team.sqlite effort build 3 --expect 1 --actor operator --reason "Initial estimate"
python3 scripts/planner.py team.sqlite deadline build 4 --expect 2 --actor operator --reason "Delivery target"
python3 scripts/planner.py team.sqlite accept requirements --expect 3 --actor operator --reason "Requirements accepted"
```

Save the following as `progress.json`. Its `spent` value is cumulative. `remaining` is a fresh estimate from the end of wave two.

```json
{"through_wave":2,"assignments":[{"id":"build","spent":1,"remaining":3}]}
```

```sh
python3 scripts/planner.py team.sqlite preview-observation progress.json --revision 4
python3 scripts/planner.py team.sqlite observe progress.json --expect 4 --actor operator --reason "Reviewed builder progress"
python3 scripts/planner.py team.sqlite show
python3 scripts/planner.py team.sqlite compare baseline --revision 4 --other-revision 5
```

The preview validates the cumulative report against revision 4 and returns the input digest, changed forecasts, and deadline effects. It opens the workspace read-only. To record the reviewed bytes, pass its `source_sha256` to `observe` with `--expect-source-sha256 DIGEST`. An edit to the report then requires a new preview, even when the database revision is still current.

The build now needs waves three through five. Its projected total is four worker-waves, one above the original estimate. Its projected finish misses wave four by one. The saved row retains the estimate at first observation, actual effort, remaining effort and forecast segments. Subsequent `effort` changes update the planning assumption. Update the remaining estimate through a new observation.

To record completion, replace the report with the following and run the commands below. The operator has confirmed the exact finish at wave five.

```json
{"through_wave":6,"assignments":[{"id":"build","spent":4,"remaining":0,"completed_wave":5}]}
```

```sh
python3 scripts/planner.py team.sqlite observe progress.json --expect 5 --actor operator --reason "Verified completed output"
python3 scripts/planner.py team.sqlite show
python3 scripts/planner.py team.sqlite accept build --expect 6 --actor operator --reason "Output meets acceptance checks"
python3 scripts/planner.py team.sqlite show
```

Before acceptance, the build is `awaiting_acceptance`, its finish is wave five, and the reviewer has no forecast start. After acceptance at wave six, the reviewer can start at wave seven. If only the report date is known, omit `completed_wave`. The planner preserves the upper bound in `completed_by_wave`. A report after a deadline may leave historical lateness unknown. When the entire feasible completion interval is past due, the planner reports the minimum and maximum delay. A completion report on or before the deadline establishes an on-time result.

Check `impact.unverified_completion_deadlines` in a preview or `unverified_completion_deadlines` in `compare`. The `before` and `after` lists name assignments whose completion dates could fall on either side of the deadline. For example, two waves of work reported complete by wave six could have met a wave-three deadline. Correcting the finish to wave five removes that uncertainty and puts the assignment in `newly_late`.

## Multiple assignments, corrections and rework

- Supply up to 64 distinct assignments in a report. Changes commit in one revision. A bad row, stale expected revision or invalid report leaves the workspace intact. Omitted assignments retain their previously recorded effort and remaining estimate. No progress accrues automatically as the clock moves.
- To record elapsed time without work, supply a later `through_wave` with an empty `assignments` array. Concurrent roles share one calendar. Two workers can spend two worker-waves in one elapsed wave. The planned staffing and outage settings govern forecasts. Cumulative operator reports provide no specific worker occupancy or historical staffing evidence.
- Each assignment uses one worker. A normal update cannot spend more additional effort than the elapsed waves since its earlier report or its latest known prerequisite acceptance. Under a legacy acceptance with an unknown date, the planner can enforce only the known bounds. An observed task with positive remaining effort requires a completion report before acceptance.
- Preview a correction with `preview-amend FILE --revision N`. Use the original report wave even if other work has advanced the calendar. The forecast keeps the current cutoff. To commit the reviewed file, pass the returned `source_sha256` to `amend FILE --expect N --expect-source-sha256 DIGEST --actor NAME --reason TEXT`. Preview again if the file or revision changes.
- Use `amend FILE --expect N --actor NAME --reason TEXT` for a correction to each included assignment's latest report at its original wave. Earlier history and other assignments are preserved. A correction cannot contradict the previous cumulative floor, an exact finish cannot precede an earlier unfinished report, and a correction cannot rewind the scenario clock. A historical fork remains available for alternate assumptions. If a later report repeats a completion from an earlier wave with unchanged effort, amending that later report without a date keeps the known finish. Include `completed_wave` to correct the finish within its original bounds.
- If a later report mistakenly reopens completed work, amend it back to the previous cumulative effort with zero remaining. The planner restores the prior completion window and any known finish. Actual extra effort still requires a new completion window. New observations store this evidence for one checkpoint. A reopening recorded by an older planner may lack it. Consult the earlier revision in that case.
- A retracted output or revised prerequisite marks previously observed, affected assignments `needs_recheck`. Actual effort remains recorded. The remaining total is unknown until every stale estimate is reviewed. Reaccept the applicable prerequisites and submit a new observation, including at the existing cutoff if no additional work occurred. An explicit acceptance then releases downstream work. Use `history` for the input digest and decisions.
- A first observation pins the assignment's original estimate for its variance. `expected_variance` is observed plus remaining effort minus that estimate. The forecast reports `unestimated_assignments` for invalidated estimates, `unforecastable_deadlines` for unschedulable unfinished work, and `unverified_completion_deadlines` for finished work with insufficient date evidence.

## Resume after a withdrawal

Run `python3 scripts/planner.py team.sqlite review-rechecks` to find the stale
observations you can report again now. Add `--revision N` to inspect a saved
cutoff. The command leaves the workspace unchanged.

If requirements, build and review were all observed and accepted in that
order, withdrawing requirements leaves just requirements in `ready`. Each
`blocked` item lists the missing direct approvals and every open exception
that affects it, including inherited holds. Recheck requirements, accept
the output when appropriate, then run the command again for build.

For a ready item, `spent` and `maximum_spent` bound the cumulative effort you
can report at `through_wave`. These bounds reflect elapsed time and known
approvals. They do not establish work performed or available staffing.
A blocked item has no maximum until its blockers clear. Supply a fresh
remaining estimate. Use `preview-observation` on the whole report before
recording it with the reviewed revision. One blocked row rejects the report.

## Upgrade and recover

The first successful observation upgrades the workspace from SQLite application format 1 to format 2 in the same transaction. Before adopting observations, make a closed-database backup if older operators need a 2.0.0-readable copy. A 2.0.0 binary rejects upgraded databases. Version 2.1 reads both formats and can replay, restore or fork pre-upgrade revisions. Restoring an early revision preserves the database format and intervening history.

If the current snapshot fails its checksum, preserve the database. Use `list` to find the current revision and `show --revision N` to verify an earlier one. Then use `fork recovered --revision N --actor NAME --reason TEXT` on that verified scenario revision. Continue with `--scenario recovered`. Forking keeps the damaged head intact for investigation. Restore from a backup if no earlier snapshot can be verified. A missing or structurally unreadable database requires a backup.
