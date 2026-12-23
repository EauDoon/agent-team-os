# Durable capacity planning

A routing plan identifies each assignment, its role, output and prerequisites. The planning workspace saves the operator's assumptions, acceptance checkpoints and exceptions alongside that contract. Open it on a local disk with Python 3.11 or later and its standard `sqlite3` module. All inputs and decisions are local planning data.

## Start with an existing plan

Run these commands from a checkout or extracted package. Use a location you control for the database. An existing file is never replaced on initialization.

```sh
python3 scripts/planner.py team.sqlite init templates/routing-plan.json --actor operator --reason "Import reviewed routing plan"
python3 scripts/planner.py team.sqlite show
python3 scripts/planner.py team.sqlite effort build 3 --expect 1 --actor operator --reason "Allow three waves for the implementation"
python3 scripts/planner.py team.sqlite deadline review 4 --expect 2 --actor operator --reason "Review is due at the end of wave four"
python3 scripts/planner.py team.sqlite fork delayed --revision 3 --actor operator --reason "Model maker availability"
python3 scripts/planner.py team.sqlite --scenario delayed outage Maker 3 4 --expect 1 --actor operator --reason "Maker unavailable during waves three and four"
python3 scripts/planner.py team.sqlite compare delayed
```

The baseline places requirements in wave 1, build in waves 2–4 and review in wave 5. The alternative pauses build after wave 2, resumes in waves 5–6 and moves review to wave 7. Both miss the declared review deadline. The report gives their individual finish waves and lateness, the changed assumption and the two-wave delivery difference.

## Plan a target backwards

```sh
python3 scripts/planner.py team.sqlite target-timing review --revision 3 --finish-by 6
python3 scripts/planner.py team.sqlite --scenario delayed target-timing review --revision 2 --finish-by 6
```

Both plans have a dependency-only earliest finish of wave 5. To meet wave 6,
requirements must start by wave 2, build by wave 3 and review by wave 6.
The outage adds two waves to the forecast. The scheduled margin falls from
one spare wave to a one-wave shortfall. This read-only question leaves the
recorded deadline in place.

Windows use remaining effort after the observation cutoff and omit accepted
work. They assume unlimited staffing and immediate handoffs. A shared
prerequisite must satisfy its earliest successor. Negative slack means the
requested timing is already impossible. `critical` includes every assignment
on a longest unfinished path, including ties. `forecast_delay` compares the
scheduler with that lower bound. Staffing, ordering and outages can all
contribute. Check `blockers` before relying on the schedule. Unresolved
work leaves scheduled timing unknown. A stale estimate or pending acceptance
also leaves the dependency windows empty.

The source plan and its SHA-256 are stored at import. Each subsequent invocation reopens the workspace independently. `--scenario NAME` selects a scenario before the command. The initial name is `baseline`. Use `list` to find every head. `show --revision N` replays a historical forecast and exposes the saved plan, accepted outputs and assumptions. Read commands return one consistent snapshot even while another process records a change.

## Choose among saved alternatives

Screen several pinned forecasts in one read, using the deadlines from
a reference revision. For the two scenarios above, try the following.

```sh
python3 scripts/planner.py team.sqlite shortlist --revision 3 --finish-by 6 --candidate baseline 3 --candidate delayed 2
```

Neither plan qualifies because both miss the review deadline. Each row
lists the reasons for exclusion. A candidate must have a complete schedule
that finishes by the target, retain every reference deadline at the same
or an earlier wave, and meet all its own deadlines, including new ones.
Unverified dates disqualify a plan. The result compares the recorded
forecasts, including their own observations and dependencies. It does
not establish that assumptions are equivalent or that a different schedule
could never work. Select up to 64 distinct scenario and revision pairs.

## Check longer work or a planned absence

Use one saved revision to evaluate a range of options without making forks.
For the opening plan, try these searches from revision 2, before setting the deadline.

```sh
python3 scripts/planner.py team.sqlite effort-room build --revision 2 --finish-by 6
python3 scripts/planner.py team.sqlite outage-starts Maker --duration 2 --first 1 --last 6 --revision 2 --finish-by 6
```

The effort search checks the current estimate and every longer estimate through
64 waves. Use it only for unobserved, unaccepted work. Read the exact list
under `qualified`. A null maximum means no tested option qualified.
The absence search checks each inclusive start from first to last, up to 64
future starts. A duration of two at wave 3 covers waves 3 and 4. Existing
outages remain in place and overlapping proposals are listed separately.

Both commands retain the current deadlines and use the recorded scheduler.
A partial forecast, uncertain deadline, late assignment or missed finish
target disqualifies a trial. Inspect its reasons before deciding. The
searches leave the calendar, estimate and history unchanged.

## Review changes since a fork

Compare two pinned revisions against the verified point where the alternative
branched off. For the opening example, run
`python3 scripts/planner.py team.sqlite review-fork delayed --source-revision 2 --revision 3`.
The Maker outage appears under `source_only`. If the baseline later records
a different Maker outage, compare that new revision to see the conflict.

The report separates one-sided edits, identical edits on both sides and
conflicting values for the same input. Missing settings appear as `null`.
It compares worker counts, role caps and outage lists, task roles, prerequisites,
estimates, deadlines, approvals, observation records, the calendar cutoff and
exception records. Each role's list of outages counts as a single setting.
The report describes net changes. It does not apply edits, check combined
feasibility or include the separate effort case journal. Exception and
observation details may be private. Keep this report in the local workspace.

## Capacity assumptions

To revise several estimates at once, start from the imported plan and
check the combined forecast before committing any of the estimates.

```sh
python3 scripts/planner.py team.sqlite preview-estimates --revision 1 --set requirements 2 --set build 3
python3 scripts/planner.py team.sqlite apply-estimates --expect 1 --set requirements 2 --set build 3 --review-sha256 DIGEST --actor operator --reason "Revise both estimates"
```

Run the second command only while revision 1 is current. Replace
`DIGEST` with the returned `review_sha256`. Each assignment must be
unobserved and unaccepted, appear once, and change its planned effort.
Use 1 to 64 waves. The preview includes delayed peers and deadline
effects. Applying records one ordinary effort revision per assignment
in sorted ID order. A failed write leaves the whole set unchanged.


To decide whether to revise an estimate, try `python3 scripts/planner.py team.sqlite preview-effort build 3 --revision 1`. It forecasts the change without creating a scenario or recording a decision. The report gives the old and proposed finish waves, assignment changes, and deadline effects. Check both completeness flags when work is on hold. The existing `effort` command records the estimate if you choose it. Both commands reject a proposal that leaves the saved state unchanged. A different estimate can still be recorded even when it leaves the finish wave unchanged.

To move a Maker outage from waves 2 through 4 to waves 4 through 5 and
test two workers in the same forecast, run
`preview-staffing --workers 2 --remove-outage Maker 2 4 --outage Maker 4 5`.
Repeat either window option to test several changes. The preview removes
exact recorded windows before adding new ones and rejects overlaps in
the resulting calendar. Check `outages` for the proposed calendar.

To try a staffing plan without creating a fork, run
`preview-staffing --workers 2 --staff Analyst 1 --staff Maker 1 --revision 5`.
Omit settings that should stay unchanged. Use each role at most once with `--staff`.
Check `after_complete` and the deadline changes under `impact`. A role can
still lack capacity during an outage. This forecasts the normal schedule
and leaves all saved decisions intact. To record the whole proposal,
copy the preview's `review_sha256` into the following command in place of `DIGEST` and repeat the same options.

```sh
python3 scripts/planner.py team.sqlite apply-staffing --workers 2 --staff Analyst 1 --staff Maker 1 --expect 5 --review-sha256 DIGEST --actor planner --reason "Cover both roles"
```

The review binds the scenario, revision, saved state and ordered changes.
The command records all changes in one transaction. It returns the starting
and final revision numbers. History and handoffs retain one ordinary revision
per change, with outage removals before additions. Repeating a saved worker
count or explicit role limit adds no revision. If the plan or proposal changes,
preview it again. A failed write leaves no partial decision.

Each assignment uses one worker of its role for its declared effort (default one wave, maximum 64). Wave numbers start at one. An assignment uses only prerequisites completed before its wave. Source budgets bound total parallel staffing. Plans without a declared cap start with one worker and allow up to 64. Work units in a routing budget still mean role attempts. Elapsed planning waves and role attempts have different units.

| Decision | Command arguments |
| --- | --- |
| Set total staffing | `workers COUNT` |
| Limit concurrent workers for one role | `staff ROLE COUNT` |
| Estimate an assignment | `effort ID WAVES` |
| Record or remove a whole-role outage | `outage ROLE FIRST LAST`, `remove-outage ROLE FIRST LAST` |
| Set or remove an assignment deadline | `deadline ID WAVE`, `clear-deadline ID` |

Role pools share the total worker limit. A zero-slot role makes its unfinished assignments and dependents unforecastable. Outages pause ongoing work for the inclusive interval. Available work resumes before new assignments. Ties go to the earliest due wave, longest remaining dependency chain by effort, then assignment ID. Forecasts are deterministic feasible schedules. Real elapsed time and optimal schedules require evidence outside this model.

`scheduled_finish` covers the schedulable portion. Read `complete_forecast`, `unforecastable_deadlines` and assignment status alongside it. In a workspace without work observations, accepted outputs are treated as complete before wave one and their actual completion time is unknown. [Observed work](observed-work.md) adds a scenario clock, measured effort and optional confirmed completion dates. With a partial forecast, a shorter finish can mean that more work is on hold.

## Find capacity without moving existing work

Inspect an inclusive future window at a saved revision.

```sh
python3 scripts/planner.py team.sqlite capacity-calendar --revision 6 --first 1 --last 10
python3 scripts/planner.py team.sqlite fit-work --revision 6 --first 1 --last 10 --duration 2 --need Analyst 1 --need Maker 1
```

The calendar groups waves between changes in assignments or outages. It
lists active assignments, roles on outage, free workers and slots available
to each role. All roles draw on the same workers. Adding their available
counts can overstate spare capacity. Worker-wave totals cover the specified
window. With an incomplete forecast they account only for scheduled work.

The second command finds continuous openings for all requested roles at
once. A start range of `[4, 6]` permits starts at 4, 5 or 6. The work must
finish within the window. Use each role once with a count of 1 to 64.
`no_fit` means the request cannot fit around this schedule. An incomplete
forecast returns `incomplete_forecast` and no start ranges. Both commands
are read-only. Neither reserves slots or shifts existing assignments.

For work that can pause, add `--split` to `fit-work`. The earliest plan
uses every available wave until the requested duration is covered. Every
segment still needs all roles together. If time runs out, `shortfall`
counts missing waves and `segments` is null. An incomplete forecast
cannot establish either a plan or a shortfall.

Add `--split --max-gap 2` when at most two idle waves may separate
segments. The planner starts again after longer pauses and returns the
earliest complete fit. A zero gap requires consecutive waves. On a miss,
`shortfall` counts waves missing from the longest usable chain.

## Compare handoffs and exception owners

Read one saved revision without editing the workspace.

```sh
python3 scripts/planner.py team.sqlite transfer-options build --revision 5
python3 scripts/planner.py team.sqlite owner-impact --revision 5
```

`transfer-options` compares each other roster role with the current assignment finish.
A ready role shows the proposed finish, lateness and changes to other deadlines.
Check `complete_forecast` before comparing scheduled finishes. A blocked role
shows its reason and a null finish. Use `review-transfer` for the full changes
to a specific destination.

`owner-impact` models clearing all open keys for one owner at a time.
Add `--together ops qa` to model those owners jointly. Supply at least two
distinct owners with open exceptions. The preview lists all selected keys
and any overlapping holds left by other owners. No exception is resolved.
`newly_scheduled` lists work that could then resume and `remaining_holds`
shows overlapping keys. `joint_tasks` lists tasks that need multiple owners
to clear direct or inherited holds. Staffing or approval can still prevent
a start. Use `preview-resolve` for a specific set of keys before acting.

## Changes, exceptions and recovery

To find the owners of every exception holding a task, run
`preview-resolve --for-task review --revision N`. Repeat `--for-task`
for other held tasks. The report groups direct and inherited exception keys
under `blocking` and lists each owner under `owners`. Review `status_after`
because clearing every hold can still leave work waiting for approval or staff.
Each selected task must have a hold. Do not mix task selection with explicit
keys. If every resolution shares an actor and reason, pass the returned
`selected` keys and review digest to `apply-resolve` as described below.

To see what would resume if several exceptions closed together, try
`preview-resolve source input --revision N` with open exception keys.
Check `newly_scheduled` and `remaining_holds` for the affected work. A task
can still lack staff or need approval after its last hold clears. The preview
omits the selected exceptions from its forecast and records no resolution.
If the same operator and reason apply to every selected hold, copy the
preview's `review_sha256` in place of `DIGEST` and use the reviewed revision.

```sh
python3 scripts/planner.py team.sqlite preview-resolve source input --revision 5
python3 scripts/planner.py team.sqlite apply-resolve source input --expect 5 --review-sha256 DIGEST --actor planner --reason "Both inputs confirmed"
```

The review covers the scenario, revision, saved state and exact set of open
keys. Order does not matter. A stale review, changed selection or failed
write leaves the whole group untouched. Success records one ordinary
`resolve` revision per key in sorted order, all in one transaction.
The receipt gives the starting and final revisions. After an interruption,
inspect `history` for the review digest before retrying. Use separate
`resolve` commands when owners need different reasons or decision makers.

Before changing prerequisites or retracting an accepted output, run
`preview-depend build --on requirements --revision N` with your proposed prerequisites
or `preview-retract build --revision N` at the saved revision you want to review.
Omit all `--on` values to preview clearing prerequisites. Read `acceptance_removed`
for every approval you would lose and `new_rechecks` for observations you would
need to review again. Check the forecast under `impact` for downstream effects.
Neither preview writes a revision. To proceed, use the same arguments with
`depend` or `retract` and pass the reviewed revision as `--expect N`.

Before restoring revision 3 from revision 7, run `preview-restore 3 --revision 7`.
Check the approvals lost and regained, changed observations and reopened or
removed holds. A shorter schedule can mean a deadline became unforecastable.
To apply that exact decision, use `restore 3 --expect 7 --review-sha256 DIGEST`
with the returned `review_sha256` and your actor and reason. The optional
digest covers both snapshots, their revisions and the scenario. A different
target requires a fresh review when using the digest. Restoring keeps all
historical revisions and leaves the separate effort case journal intact.

Every edit requires `--actor NAME --reason TEXT --expect REVISION`. The expected revision guards against stale writes across processes. A rejected edit leaves the current revision intact. Read the latest decision before retrying. Actor and owner labels are supplied by operators. Keep the workspace in trusted local storage with appropriate filesystem access.

| Operator decision | Behavior |
| --- | --- |
| `accept ID` | Record acceptance only after all prerequisites are accepted and every applicable exception is closed. |
| `retract ID` | Remove the acceptance and every acceptance that relied on it. |
| `depend ID --on ID --on ID` | Replace direct prerequisites. Omit all `--on` values to clear them. The original routing checks reject unknown assignments, cycles and resource conflicts. Changes invalidate affected accepted outputs. |
| `open ID KEY --owner OWNER` | Open an exception for an unfinished assignment. The forecast lists its owner, rationale and all affected work. Retract an accepted output before placing a hold. |
| `resolve KEY` | Record who resolved the exception and why. Other open exceptions continue to hold their affected work. |
| `fork NAME --revision N` | Start a separate scenario at a known revision. Its first event records the source scenario and revision. Include actor and reason. |
| `compare OTHER` | Compare worker assumptions, exceptions, deadlines, direct dependencies, schedule segments and completion. Use `--revision N --other-revision M` to pin both sides. |
| `history --revision N --limit COUNT` | Read decisions at or before a revision, including actor, reason, UTC time, changed inputs, removed acceptances and snapshot digest. |
| `restore N` | Make the selected earlier snapshot the new head in the current scenario. Later historical events remain available. |

The SQLite transaction records an edit and its history together. Initialization publishes a committed database through an exclusive local hard link. Database snapshots carry a SHA-256 for accidental corruption detection. A user with direct write access to the database can alter its contents and its hashes. Keep the file on local storage with transactional SQLite locking and hard-link support.

### Back up a working plan

Before a format upgrade or a major change, save a complete copy under a
new name. Other operators can keep their workspaces open.

```sh
python3 scripts/planner.py team.sqlite backup --output saved.sqlite
python3 scripts/planner.py saved.sqlite list
python3 scripts/planner.py saved.sqlite show --revision 1
```

The backup includes every scenario, its history and the effort case journal
at one committed point in time. It contains the original briefs and operator
details. Keep it local. Use `handoff` for a portable forecast. The receipt
lists the workspace format, scenario heads and number of cases.
The planner checks the SQLite copy, revision sequence, snapshot checksums
and case records before creating the destination. Choose a fresh filename
in an existing directory without leftover SQLite companion files.

To resume, run `backup` on the saved copy with a fresh working filename
and point subsequent commands there. The original copy remains available.
The workspace format stays the same. A backup cannot recover decisions
made after its snapshot. If the workspace is busy, retry when the writer
finishes. For a manual file copy, close all planner processes first.

## Review earlier dates in a portable handoff

Use the digest supplied by the exporting operator. Add `--archive` for a ZIP.
Both views verify the complete input before producing results.

```sh
python3 scripts/review_handoff.py handoff.json --sha256 "$DIGEST" --commitments-at 3
python3 scripts/review_handoff.py handoff.json --sha256 "$DIGEST" --deadline-edits
```

Choose a revision in the handoff with at least one dated task. The first
view follows that fixed group of numeric task aliases from the chosen
revision forward. Signed variance is finish minus original due wave.
Positive values mean a miss. The range stays visible when the exact
completion is unknown. Later dates can change or disappear without
changing the original comparison. A forecast is a projection. Acceptance
alone supplies no completion time.

The second view lists adjacent date edits only. It applies both dates
to the same later evidence. For example, finishing at 5 misses a date of
3 but meets an extension to 5. A missing date has no verdict. This view
does not reschedule work or infer who changed a date. The handoff omits
private history, so a numeric alias cannot prove work continuity across a
restore. Use the original workspace to review lineage.

## Migration and verification

Existing routing plans retain `agent-team-plan/v0.1`. Import each selected plan once with `init`. A transient capacity inspection has no saved acceptance state. Record any confirmed acceptances dependency-first and re-enter staffing assumptions. Existing inspection, authoring and wire-validation commands continue to read their original formats. The planning database has its own format revision independent of the package and wire versions.

The acceptance suite in the source checkout is `python3 -m unittest discover -s tests -p test_planner.py -v`. It covers imports, weighted forecasts, role limits and outages, deadlines, scenario branching and comparison, dependency edits, acceptance invalidation, concurrent writers, exception resolution, restart and restoration. The package uses the same `scripts/planner.py` entry point as the checkout.


### Acceptance ledger

| Workflow | Observable acceptance case |
| --- | --- |
| Durable import | Remove the original JSON and reopen revision one from another process. Its source digest matches the imported bytes. |
| Assignment effort | A three-wave maker assignment occupies three worker-waves before its reviewer can begin. |
| Role staffing | A shared one-slot maker pool serializes two independent maker assignments. Zero slots identifies unforecastable descendants. |
| Temporary outage | A two-wave outage splits an in-progress assignment into two segments. Removing the window restores its original finish. |
| Deadline review | A late assignment, an on-time assignment and a held assignment with unknown finish produce distinct reports. |
| Scenario branching | Fork an earlier head and change its staff. The original retains its own revision and assumptions. |
| Scenario comparison | Compare two pinned revisions and see both timing shifts and prerequisite changes with identical timing. |
| Acceptance checkpoints | Reject premature acceptance and retract affected descendants while retaining an unrelated accepted output. |
| Exception management | Open two owned exceptions against one assignment. Resolve the first and verify the second still holds downstream work. |
| Dependency revision | Reject a cycle. Apply a valid new prerequisite, invalidate affected acceptances and retain the source plan file. |
| Recovery and history | Restore a previous snapshot and inspect the intervening decisions. Two competing edits against one revision yield one committed decision. |
