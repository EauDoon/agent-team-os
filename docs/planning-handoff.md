# Review a planning scenario offline

An operator can give a reviewer one local evidence file covering a selected slice of a scenario. Each revision includes its decision category and the numeric inputs needed to recompute the forecast. The reviewer can examine the timeline, inspect an individual forecast or compare two revisions using the extracted Agent Team package.

## Create a handoff

The example below starts with a fresh 2.2 checkout or extracted package. Use a new local workspace and output path.

```sh
python3 scripts/planner.py team.sqlite init templates/routing-plan.json --actor operator --reason "Reviewed routing plan"
python3 scripts/planner.py team.sqlite effort build 3 --expect 1 --actor operator --reason "Three-wave build"
python3 scripts/planner.py team.sqlite accept requirements --expect 2 --actor operator --reason "Requirements accepted"
```

Save this local report as `observed.json`.

```json
{"through_wave":2,"assignments":[{"id":"build","spent":1,"remaining":3}]}
```

```sh
python3 scripts/planner.py team.sqlite observe observed.json --expect 3 --actor operator --reason "Checked progress"
python3 scripts/planner.py team.sqlite handoff --from-revision 2 --revision 4 --output review.json
```

Retain the `sha256` from the export receipt independently of the evidence file. The inclusive range selects exactly three decisions. For a named alternative, place `--scenario NAME` after the database path and before `handoff`. Each export contains 1–16 consecutive revisions and is limited to 1 MiB. If it exceeds either limit, select a smaller range. A one-revision export gives a standalone snapshot.

Export reads a consistent SQLite snapshot, verifies each selected snapshot checksum, and recomputes the forecasts from the portable inputs. It creates the complete output exclusively on the same filesystem. A missing or damaged revision in the range prevents publication. Selecting an earlier verified range can recover evidence when a later head is damaged. Export opens supported planning databases read-only. The released 2.9 planner reads formats 1 through 4. The current source also reads format 5. A [collective signoff recall](signoff-recall.md) uses numeric cohort aliases in a v3 handoff. The exporter verifies the stored recall receipt and applied change before writing the file.

## Export a longer review

For a longer history, add `--archive` and choose a fresh ZIP path.

```sh
python3 scripts/planner.py team.sqlite handoff --archive --from-revision 1 --revision 35 --output review.zip
```

The planner reads up to 256 consecutive revisions in one transaction and
creates ordinary JSON handoffs of at most 16 frames and 1 MiB each. It also
checks transitions at part boundaries. A missing or invalid revision prevents
publication of the entire ZIP. An existing destination is never replaced.

Keep the returned receipt separately. Pass the ZIP and its top-level
`sha256` directly to the reviewer. Every part and boundary is checked before
the reviewer reports any result. You can also use an individual JSON file
with its own digest from the receipt.

```sh
python3 scripts/review_handoff.py review.zip --archive --sha256 EXPECTED_SHA256 --compare 16 17
python3 scripts/review_handoff.py review.zip --archive --sha256 EXPECTED_SHA256 --deadline-changes
```

Use `--deadline-changes` on either format to find slips and recoveries
between consecutive revisions. The first frame sets the starting state.
Each subsequent change shows the decision, task and both deadline rows.
A null side means that the task had no deadline on that side. Changes in
the evidence basis and delay bounds also appear.

## Verify and replay

Use an independent copy of the same reviewed package. Replace `EXPECTED_SHA256` with the exact 64-character value retained from the export receipt.

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --revision 4
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --compare 3 4
```

The first command returns the decision category, calendar, outstanding and observed effort, and forecast finish for each revision. The second returns the numeric model and recomputed task forecasts at revision 4. In this example the build, task 1, has one spent worker-wave, three remaining and a projected finish at wave five. The last command compares individual assignment assumptions, readiness, schedule segments and totals. All three commands verify every included revision before returning results. A rejected file or a revision outside the supplied range produces a nonzero exit.

Task and role numbers are one-based. They follow the source planner's sorted identifier order so scheduling ties replay identically. The operator can resolve a reviewer's task or role reference privately at the source.

```sh
python3 scripts/planner.py team.sqlite handoff-map --revision 4
```

Ranges containing a [checkpoint role transfer](role-transfer.md) use handoff v2. Role numbers then identify the original roster even when a slot has no current assignment. Staffing details for vacant slots are omitted. Use a 2.9 reader for these ranges.

The map contains local assignment IDs and role names. The export receipt and evidence file omit this map.

## What crosses the review boundary

The evidence file contains revision numbers, decision categories, task and role counts, dependency topology, staffing, outage and deadline waves, acceptance, open-exception counts, observed effort, remaining estimates, completion bounds and per-revision forecast digests. These details can reveal project structure and timing, especially to someone familiar with the project. Inspect the selected range before sharing.

Source names, objectives, briefs, output names, paths, scenario names, actor names, exception owners, rationales, observation-file digests and unrelated revisions stay in the workspace. Sibling scenarios and later activity cannot change the bytes of a previously selected export. The operator controls any transmission of the resulting file.

The recipient checks the exact file digest and independently derives forecasts from the numeric inputs. A matching digest proves agreement with the retained bytes. Publisher identity and the truth of an operator's reports require separate evidence. Each frame describes the recorded operation category and modeled state. Replaying forecasts cannot reconstruct the omitted decision arguments or authenticate the private history. The recipient tool opens no planning database and applies no decisions.

## Review staffing for one role

Run `python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --role 2`
to see the assigned tasks, staffing cap and outage windows at each revision.
`scheduled_worker_waves` counts work in forecast segments only. Two workers
scheduled together for one wave contribute two worker-waves. `peak_workers`
gives the largest simultaneous count and `peak_wave` the first such wave,
or null when no work is scheduled.

Check `unscheduled_tasks` before treating a lower peak as spare capacity.
These tasks have remaining or unestimated work without a schedule.
A transferred task belongs to its new role from that revision onward.
The forecast excludes past work, even if the task changes roles.

## Find the fewest workers for a target finish

To check which revisions can finish by wave 8, run

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --finish-by 8
```

Each revision keeps its own role limits, outages, dependencies and observations.
A `met` row gives the smallest total worker count that meets the target with
the planner's scheduling order. Check `late_tasks` for scheduled tasks that
still miss individual deadlines. The forecast cannot establish the best
possible task ordering or whether the source plan allows that many workers.

- `missed` means no worker count meets the target under this schedule.
- `blocked` means the forecast is incomplete. Use `--blockers` to find the causes.
- `elapsed` means the target wave has passed or ended with work remaining.
- `no_work` means nothing remains to schedule.

Only `met` gives a worker count. Use it with `--preview-staffing` to inspect
changes in task timing before proposing a staffing decision.

## Preview staffing changes

Estimate whether two workers and a limit of one worker in role 3 can
meet the deadlines in each revision.

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --preview-staffing 2 --staff 3 1
```

Set the total worker count from 1 to 64. Optionally repeat `--staff ROLE CAP`
for distinct roles. A cap of zero removes staffing for that role. Unspecified
caps, outages and open holds stay in effect. Use roles assigned in at least
one revision. The reader lists any selected role with no tasks at a given
revision in `vacant_roles` and skips its cap for that revision.

Compare `newly_scheduled`, `no_longer_scheduled`, `still_held` and
`newly_late` before relying on `after_finish`. A shorter forecast can
mean work dropped off the schedule. Check `after_complete`.
The handoff omits the original plan budget. The operator must check a
proposal against that budget in the source planner before applying it.

## Preview clearing holds

A recipient can estimate which work would resume if the operator resolved every
open exception on selected tasks. Use the task numbers in `hold_sources`.

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --preview-resolve 5 1
```

Each task number must be distinct and have an open exception somewhere in
the range. Each revision starts from its own verified inputs. The preview
clears all exceptions on the selected tasks in memory for that revision.
The file omits exception IDs, so a recipient cannot select one exception
among several on a task. Only the operator can record actual resolutions.

Check `removed_exceptions`, `newly_scheduled`, `still_held` and `newly_late`.
The `changes` list includes effects on other tasks competing for workers.
An empty `still_held` list can coincide with an incomplete forecast if a
role has no staff. Check `after_complete` before relying on `after_finish`.

When a hold and a staffing shortage overlap, test both changes together.
For example, clear task 5 and allow two workers in role 2 with two workers
available overall.

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --preview-resolve 5 --preview-staffing 2 --staff 2 2
```

Each revision compares the recorded forecast directly with the combined
proposal. Check `after_complete` and `newly_late` together. Restoring the
schedule can reveal a missed deadline that neither change alone could show.

## Find every scheduling blocker

Use `python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --blockers`
to see which tasks prevent work from reaching the schedule. Each revision
lists the direct sources and the tasks affected by each, including the
source itself. Use `blocked_tasks` for a count without duplicates.

A source can have an open exception (`held`), a stale observation
(`needs_recheck`), completion waiting for approval (`awaiting_acceptance`)
or a role with zero capacity (`unstaffed`). Several causes can overlap.
For example, a task on hold may also have no staff. Clearing the hold
alone would leave its dependents waiting. A temporary outage can delay a
scheduled task without blocking it.

## Follow one task

To find a temporary hold even when the first and last forecasts agree, run

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --task 1
```

Each row shows the selected task’s inputs and forecast at one revision,
including revisions with no deadline. `hold_sources` lists task numbers
with open exceptions on the selected task or any of its prerequisites.
Each source appears once, even if several dependency paths reach it.
An empty list can still accompany a delay from staffing or pending approval.
Consult the same revision with `--revision` to review other tasks.

## Deadline bounds

Review every dated task in the range in one command.

```sh
python3 scripts/review_handoff.py review.json --sha256 EXPECTED_SHA256 --deadlines
```

Each revision lists the numeric task alias, due wave, status and delay bounds
for dates in force at that revision. A cleared date disappears from the next
list. The list is empty when no dates apply. The reader verifies the whole
handoff before returning any rows.

- Read `basis` first. A `forecast` projects scheduled work. An `observation`
  uses reported completion evidence. A blocked task or approval without
  completion evidence can have an `unavailable` basis and an `unknown` result.
- An `assessment` of `late` means even the minimum delay is positive.
  `on_time` means the maximum delay is zero. An `uncertain` interval covers
  both on-time and late possibilities.
- For the original due date across subsequent changes, use the planner's
  [commitment outcomes](commitment-outcomes.md) in the source workspace.

A completion interval can prove that an assignment was late even when the exact delay is unknown. A task unfinished at wave three and reported complete by wave five, with a deadline at wave two, is at least two and at most three waves late. Its row reports `late_by_min: 2`, `late_by_max: 3`, and `late_by: null`. The planner includes the assignment in its late list. When a deadline falls inside the completion interval, the historical outcome remains uncertain.
