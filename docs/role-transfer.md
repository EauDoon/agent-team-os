# Hand over unfinished work at a checkpoint

An assignment can have work already recorded when its specialist becomes unavailable. Increasing another role's capacity leaves the assignment with its current role. Use a checkpoint handover to change responsibility for the remaining work while preserving which role supplied earlier effort. This records an operator's local planning decision. Confirm the incoming role can perform the existing task within its access scope before recording the change.

## Rehearse and record a transfer

Start a fresh workspace in a checkout or extracted kit. Build is due at wave 2. The Maker works wave 1 and is unavailable in wave 2. The Analyst is unavailable in wave 1 and can cover wave 2. The [opening checkpoint](../examples/transfer-opening.json) records one worker-wave spent and one remaining.

```sh
python3 scripts/planner.py transfer.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Start synthetic coverage exercise"
python3 scripts/planner.py transfer.sqlite deadline build 2 --expect 1 --actor lead --reason "Commit build at wave two"
python3 scripts/planner.py transfer.sqlite outage Maker 2 2 --expect 2 --actor lead --reason "Maker unavailable at wave two"
python3 scripts/planner.py transfer.sqlite outage Analyst 1 1 --expect 3 --actor lead --reason "Analyst unavailable at wave one"
python3 scripts/planner.py transfer.sqlite observe examples/transfer-opening.json --expect 4 --actor operator --reason "Confirm outgoing balance"
python3 scripts/planner.py transfer.sqlite deadline-check --revision 5
python3 scripts/planner.py transfer.sqlite review-transfer build --to Analyst --revision 5
python3 scripts/planner.py transfer.sqlite transfer-role build --to Analyst --expect 5 --actor operator --reason "Analyst reviewed the existing scoped brief"
python3 scripts/planner.py transfer.sqlite deadline-check --revision 6
python3 scripts/planner.py transfer.sqlite history --limit 1
```

Before transfer the earliest build finish is wave 3. The preview shows build finishing in wave 2 with the Analyst, and lists changed peer forecasts as well. Moving work into a role can delay a different task. A ready preview establishes eligibility to record the transfer; use the joint deadline check for a scheduling proof when commitments matter.

The guarded write records one decision with the outgoing and incoming roles, checkpoint wave, cumulative spent and remaining effort, actor, reason, reviewed revision and digests of the reviewed observation and forecast change. The assignment ID, output, write resources, access scope, prerequisites and acceptance requirements remain with the original task. Recorded staffing limits and outages apply to the same roles as before.

## Check the actual split and restore

```sh
python3 scripts/planner.py transfer.sqlite observe examples/transfer-completion.json --expect 6 --actor operator --reason "Confirm build finished at wave two"
python3 scripts/planner.py transfer.sqlite effort-reconciliation --revision 7 --calendar-revision 4
python3 scripts/planner.py transfer.sqlite commitment-outcomes --commitment-revision 5 --revision 7
python3 scripts/planner.py transfer.sqlite restore 5 --expect 7 --actor lead --reason "Recover pre-transfer exercise state"
python3 scripts/planner.py transfer.sqlite show --revision 8
python3 scripts/planner.py transfer.sqlite effort-reconciliation --revision 7 --calendar-revision 4
```

| Recorded work | Reported increment | Role used to reconcile it |
| --- | ---: | --- |
| Through wave 1 | 1 | Maker |
| After wave 1 and through wave 2 | 1 | Analyst |

Both units fit the pinned calendar. Assigning both units to either role would leave one unit uncovered. The observed finish meets the original wave-2 commitment. A restore returns the prior assignment and observations; pinned revision 7 continues to show the historical split. A fork can rehearse another decision independently.

## When the incoming role is also unavailable

Continue after restoring revision 5. Fork it before changing the Analyst calendar. This control keeps both the original scenario and the recorded handover available.

```sh
python3 scripts/planner.py transfer.sqlite fork delayed --revision 5 --actor lead --reason "Check a second absence"
python3 scripts/planner.py transfer.sqlite --scenario delayed outage Analyst 2 2 --expect 1 --actor lead --reason "Incoming specialist also absent"
python3 scripts/planner.py transfer.sqlite --scenario delayed review-transfer build --to Analyst --revision 2
python3 scripts/planner.py transfer.sqlite --scenario delayed transfer-role build --to Analyst --expect 2 --actor lead --reason "Assign subsequent coverage"
python3 scripts/planner.py transfer.sqlite --scenario delayed deadline-check --revision 3
```

The preview forecasts wave 3 on either role. The assignment can change hands, but the wave-2 commitment is infeasible on this calendar. A role with a zero staffing cap is ineligible altogether.

## Eligibility and corrections

- Select a different role from the imported roster. A role with no remaining assignments stays available for staffing edits and future handovers. A zero incoming role cap refuses the transfer. Outages appear in the candidate forecast.
- The selected assignment must have positive spent and remaining effort in a task-specific checkpoint at the current scenario wave. Submit a fresh observation if another task advanced the clock. Clear blocking exceptions, accept its prerequisites and recheck stale estimates first. Completed and accepted outputs are ineligible.
- An amendment to the boundary report still applies to the original report and role, even when the current assignment has moved. A later ordinary report charges only the new cumulative increment to the role responsible at that report. If a correction shows the output was already complete, review the original transfer assumption. The earlier pinned decision remains available.
- Transfer does not certify qualification, confer permissions, contact a worker, change reported work, or supply a real timesheet. The operator remains responsible for those judgments.

## Workspace and portable review compatibility

The first successful transfer upgrades the SQLite workspace to application format 4. A preview or rejected write leaves the database alone. Version 2.9 reads formats 1–4 and preserves the format-3 case journal. Format 4 remains in effect after restoring an earlier plan. Keep a closed-database backup before transfer if 2.8 or older operators must retain access to their prior workspace. Those clients reject format 4.

Use the [portable review commands](planning-handoff.md) when a reviewer needs to inspect a role transition offline. A range containing transferred state uses `agent-team-planning-handoff/v2` so numeric task and role aliases remain stable across transfer and restore. Its role slots disclose roster size; a vacant role's capacity and outages are omitted. Use the local `handoff-map` for role names. A v2 verifier checks the visible change between consecutive frames labelled as a transfer and recomputes their forecasts. A range starting at the transfer has no preceding frame against which to verify that transition. Use the external digest and trusted local source for provenance. Existing v1 evidence remains supported, and ranges entirely in pre-transfer state continue to use v1.
