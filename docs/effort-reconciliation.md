# Could the recorded work fit the staffing calendar?

## Recheck outstanding work and earlier resolutions

Run `python3 scripts/planner.py effort.sqlite effort-case triage` to recheck every currently open case against its own opening calendar and cohort. A case with eligible evidence still needs an explicit close decision. Use `effort-case recurrences` to find resolved shortages that returned after later changes, including a restore. It reports the resolution revision and the current shortage without reopening anything. Withdrawn cases appear in neither view.

Both commands default to the latest planning revision. `--as-of N` pins the planning evidence while using the **current** decision journal. Cases opened after N are excluded. A recurrence needs evidence strictly later than the resolution. Use `effort-case review KEY --as-of N` to inspect a single calculation. Scope-limited studies are inconclusive. Counts describe cases, since several may cover the same work.

For example, open two cases after revision 5 in the example below, both on evidence 3 and using calendars 1 and 5 respectively. After the correction at revision 6, triage shows one unit short on calendar 1 and an eligible case on calendar 5. Close the second case, then restore revision 5. At revision 7 recurrences shows four required units for three slots on calendar 5. The resolved decision remains in the journal.

Two operators can each report a worker-wave by the end of wave 1. Each report is individually valid. Together they would require two people. Reconcile their checkpoints against a saved staffing calendar before using that calendar to explain the work.

## Review one set of reports against three calendars

Use a new database from a checkout or extracted kit. The [synthetic plan](../examples/deadline-extension-plan.json) starts with one total worker. Approval and build are independent. Both report zero spent through wave 1 and two spent through wave 3.

```sh
python3 scripts/planner.py effort.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Start effort review"
python3 scripts/planner.py effort.sqlite observe examples/effort-opening.json --expect 1 --actor lead --reason "Confirm both opening balances"
python3 scripts/planner.py effort.sqlite observe examples/effort-closing.json --expect 2 --actor lead --reason "Record both closing balances"
python3 scripts/planner.py effort.sqlite workers 2 --expect 3 --actor lead --reason "Compare two total workers"
python3 scripts/planner.py effort.sqlite outage Maker 3 3 --expect 4 --actor lead --reason "Check a one-wave absence"
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 3 --calendar-revision 1
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 3 --calendar-revision 4
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 3 --calendar-revision 5
```

| Calendar revision | Available during waves 2 and 3 | Required | Maximum placeable | Shortfall |
| --- | --- | ---: | ---: | ---: |
| 1 | One worker | 4 | 2 | 2 |
| 4 | Two workers, both roles available | 4 | 4 | 0 |
| 5 | Two workers, Maker unavailable at wave 3 | 4 | 3 | 1 |

Approval and build can each occupy waves 2 and 3 under calendar 4. Under calendar 5 only one of build's two units fits; the other worker cannot substitute for an unavailable Maker. A later empty clock update leaves those earlier work windows intact.

## Correct a report and recover its prior evidence

Suppose the operator confirms that build spent one unit through wave 3. Record the correction at its original checkpoint. The two-worker calendar with the Maker outage now fits all three units. A read at evidence revision 3 still returns the original shortfall.

```sh
python3 scripts/planner.py effort.sqlite amend examples/effort-correction.json --expect 5 --actor lead --reason "Correct build from two units to one"
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 6 --calendar-revision 5
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 3 --calendar-revision 5
python3 scripts/planner.py effort.sqlite restore 5 --expect 6 --actor lead --reason "Recover original exercise evidence"
python3 scripts/planner.py effort.sqlite effort-reconciliation --revision 7 --calendar-revision 5
```

Use a correction only when supported by the operator's evidence. A shortfall can also reflect incorrect staffing assumptions or unrecorded staffing. The reconciliation itself opens the database read-only.

## Interpret the result

- `fits` means the report includes one valid placement of every recorded increment under the selected calendar. Spans are inclusive. They describe possible waves; actual staffing, individual identities, substitution, overtime and exact occupancy require independent evidence.
- `shortfall` gives the exact number of units that cannot fit and a maximum partial placement. A different partial placement may assign the shortage differently. The `minimum_cut` lists network edges whose capacities sum to `maximum_placeable`, an upper bound attained by the placement. A zero-capacity role boundary can explain a complete outage.
- `no_reported_effort` means there were no positive increments in the selected history. An empty report or an unknown historical roster supplies no proof that nobody worked.
- `scope_limit` means there were more than 128 positive increments. The report gives no feasibility verdict or partial total in that case. Large wave numbers alone do not exhaust this limit.

The evidence and calendar revisions belong to the same scenario and may differ in either order. The comparison applies the selected total workers, per-role caps and inclusive outage windows to the entire evidence period. Earlier or later plan edits do not create a historical roster. The method follows effective restores and inherited fork history. An amendment supersedes its own report. Every positive increment is measured against its preceding cumulative balance. A spent unit occupies one wave for its task after its previous checkpoint and any known prerequisite acceptance. Completion evidence can tighten the upper wave for earlier cumulative work; delivery at a wave does not establish that someone worked during that exact wave. Each increment identifies its original checkpoint, its effective report (including an amendment on a fork), and the report that supplied its upper bound. Look up these scenario and revision pairs in local history.

If several reports repeat the same completed effort, an amendment to its
exact finish can move the upper bound earlier or later within the original
completion window. The corrected date cannot extend a different checkpoint
or move earlier work into a later round of rework. The original revision still
replays with its earlier date. A case opened under the former calculation
retains its original receipt. Reviewing it applies the corrected calculation
to the selected evidence.

The calculation divides time only where a work window or outage starts or ends. In each period, an increment can occupy at most one unit per wave, all increments of a role share its capacity, and all roles share the total workers. Integral maximum flow computes how many units can fit. The returned wave spans realize that allocation without expanding a long calendar. Validate a placement by counting the units per increment and checking task, role and global occupancy in each period.

The comparison uses local planning and reporting evidence. It does not change the observations or establish a timesheet, historical headcount, or cause of a discrepancy. For the separate question of delivery against promised dates, use the [commitment retrospective](commitment-outcomes.md).
