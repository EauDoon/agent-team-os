# Investigate a collective staffing discrepancy

A one-wave staffing shortfall can involve several tasks. The partial placement used to demonstrate the shortage can leave different tasks uncovered. Open a case for the team and keep its reports available for correction. The case records a responsible owner, the original evidence revision and the staffing calendar used to measure the discrepancy.

## Open a case without holding work

In a checkout or extracted kit, run the first command block in the [effort reconciliation guide](effort-reconciliation.md). Stop before its correction. The database is at revision 5. Reports at revision 3 require four worker-waves. Under calendar 5, the Maker outage allows only three.

```sh
python3 scripts/planner.py effort.sqlite effort-case open July-review --evidence-revision 3 --calendar-revision 5 --expect 5 --owner coordinator --actor reviewer --reason "Review the one-wave staffing discrepancy"
python3 scripts/planner.py effort.sqlite effort-case list
python3 scripts/planner.py effort.sqlite effort-case review July-review
```

The case is open, with a shortfall of one. The planning head is still 5. Case events live in a separate local journal. They neither accept work nor place task holds. An existing task hold continues to follow its normal rules. Owners and actors are locally entered names.

## Correct the evidence and resolve

Calendar 4 would fit all four units. The case always retests calendar 5. Its review uses only increments from its original report cohort, with subsequent corrections to those reports. If a later report establishes an earlier completion, that upper bound still applies to the original work. Additional ordinary reports are outside the case's demand.

```sh
python3 scripts/planner.py effort.sqlite amend examples/effort-correction.json --expect 5 --actor coordinator --reason "Verified build spent one wave"
python3 scripts/planner.py effort.sqlite effort-case review July-review
python3 scripts/planner.py effort.sqlite effort-case close July-review --expect 6 --actor reviewer --reason "Original cohort now fits the recorded calendar"
python3 scripts/planner.py effort.sqlite effort-case show July-review
python3 scripts/planner.py effort.sqlite effort-case list --status resolved
```

Review now gives three required and three placeable. Closing repeats the opening proof and the current comparison within one write transaction. The ending lists each changed amount and the scenario and revision of its effective correction, including changes to zero. It records `verified_fit`, the evidence and calendar pins, the planning revision and a digest of the corrected inputs. The opening still records four required and three placeable. A stale expected planning revision or an unresolved shortage leaves the journal unchanged. A second terminal decision is refused.

## Restore and replay a decision

```sh
python3 scripts/planner.py effort.sqlite restore 5 --expect 6 --actor coordinator --reason "Recover original exercise state"
python3 scripts/planner.py effort.sqlite effort-case show July-review
python3 scripts/planner.py effort.sqlite effort-case review July-review --as-of 6
python3 scripts/planner.py effort.sqlite effort-case review July-review --as-of 7
```

The case remains resolved **at revision 6**. Revision 7 again shows the original shortage. Open a new case with a fresh key to track a recurrence. New forks inherit the underlying work reports; their scenario case lists start empty. Historical reviews use the selected scenario and both pinned records. A review that restores past the opening evidence cannot certify its corrections.

## Handle an inconclusive or withdrawn case

- Opening requires a proved positive shortfall that remains present on the current effective history. Fit, zero work, an unsupported scope or missing evidence cannot open a case. An open case with the same checkpoint cohort, effective inputs and staffing assumptions prevents a duplicate even when another planning revision has the same content. An additional checkpoint with zero spent can change cohort membership because it can later be amended.
- Closing requires the original cohort to fit the original calendar. An explicit correction that reduces all of its recorded effort to zero receives the separate `corrected_to_zero` disposition. Dropping original reports by restoring an earlier snapshot cannot produce that disposition.
- If the original calendar was inappropriate, evidence is inaccessible, or the team ends the investigation for another reason, use `effort-case withdraw KEY --expect HEAD --actor NAME --reason TEXT`. The outcome is `withdrawn` and carries no verified resolution. The original receipt remains available. Use a new key for a separate investigation.
- A correction follows the [observation rules](observed-work.md). A task's latest report can be amended at its recorded wave. A reason alone cannot revise an earlier work checkpoint. Confirm any factual correction before entering it.
- The default queue shows open cases. Use `list --status all`, `show KEY` for the complete opening and terminal event, or `review KEY --as-of REV` for the comparable allocation and shortage. The case's proof digest covers pinned staffing inputs and auditable increments. These checks assume a trusted local database. They do not authenticate people, verify actual staffing or transmit case information.

## Workspace compatibility

Opening the first case migrates that workspace to SQLite application format 3 in the same transaction as its opening event. Reads and unsuccessful opens leave format-1 and format-2 workspaces unchanged. Before using cases, make a closed-database backup if operators need to retain access with 2.7 or older clients. Those clients reject format 3. Use 2.8 to read the journal and continue planning. Restoring an earlier planning revision does not downgrade the workspace or erase cases. Portable forecast handoffs carry their existing planning evidence; case ownership, reasons and receipts stay in the workspace.
