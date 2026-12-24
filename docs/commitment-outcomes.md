# Which commitments did the team meet?

Freeze the outstanding due dates at a saved revision, then ask what later **recorded work** establishes about them. A schedule can show a viable plan before work starts. Its finish waves cannot establish what happened. Moving or clearing today's deadlines leaves the original cohort intact.

## Replay a revised commitment

From a checkout or extracted kit, run the first command block of the [date adoption guide](date-adoption.md) on a fresh database. Stop after the history read, with `baseline` at revision 7. It commits to approval at wave 1, review at 3 and build at 5. Later the operator changes the review deadline and removes the build deadline.

```sh
python3 scripts/planner.py review.sqlite deadline review 6 --expect 7 --actor lead --reason "Revise current review date"
python3 scripts/planner.py review.sqlite clear-deadline build --expect 8 --actor lead --reason "Remove current build deadline"
python3 scripts/planner.py review.sqlite accept criteria --expect 9 --actor lead --reason "Accept prerequisite"
python3 scripts/planner.py review.sqlite observe examples/commitment-progress.json --expect 10 --actor lead --reason "Record observed completion dates"
python3 scripts/planner.py review.sqlite commitment-outcomes --commitment-revision 7 --revision 11
```

| Task | Committed due | Current due | Recorded finish | Verdict |
| --- | --- | --- | --- | --- |
| approval | 1 | 1 | 1 | Met |
| build | 5 | cleared | 5 | Met |
| review | 3 | 6 | 4 | Missed by one wave |

The current review deadline gives an on-time result. The retrospective uses the due date saved at revision 7. Every row includes the two dates, evidence basis and lower and upper bounds on delay. Acceptance and its recorded wave are shown separately. Work reports are operator evidence with the [observation rules](observed-work.md). Neither a staffing plan nor this report verifies delivery outside the workspace.

## Correct evidence and recover

The first record includes an exact review finish. The second record corrects it to a completion reported by wave 5 with its exact wave unknown.

```sh
python3 scripts/planner.py review.sqlite amend examples/commitment-correction.json --expect 11 --actor lead --reason "Withdraw unverified exact review wave"
python3 scripts/planner.py review.sqlite commitment-outcomes --commitment-revision 7 --revision 12
python3 scripts/planner.py review.sqlite commitment-outcomes --commitment-revision 7 --revision 11
python3 scripts/planner.py review.sqlite restore 11 --expect 12 --actor lead --reason "Recover exact-evidence exercise"
python3 scripts/planner.py review.sqlite commitment-outcomes --commitment-revision 7 --revision 13
```

At revision 12 the possible review finish is wave 1 through 5 and the original due date is 3. The possible delay is zero to two waves, so the verdict is indeterminate. The earlier pinned review still reports one wave late. Revision 13 recovers that evidence. The outcome command opens the database read-only and requires both revisions from the same scenario.

## Find changes after a correction

After the exercise above, compare the same commitments before and after
the correction in one read-only transaction.

```sh
python3 scripts/planner.py review.sqlite commitment-outcomes --commitment-revision 7 --since-revision 11 --revision 12
```

Review moves from missed to indeterminate. Look in
`comparison.now_indeterminate` for its name, `comparison.previous.review`
for the earlier evidence, and `assignments.review` for the corrected interval.
The original due wave remains 3.

The earlier evidence revision must fall between the commitment and final
revisions, inclusive. `newly_met` and `newly_missed` identify individual
verdict changes even if two corrections cancel out in the totals.
`delay_bounds_changed` includes changes in the size or certainty of a delay.
`current_due_changed` identifies moves to the present target, including
cleared dates. A date move alone cannot change a verdict on the original
commitment. `previous` includes only the rows that changed. The comparison
reads both histories, including any restores, and can take longer on large
workspaces.

## Assess the evidence

- The cohort includes each outstanding dated assignment at the commitment revision. Work already accepted there, or reported complete there with no recheck pending, is excluded. A completion that a later change has flagged for a recheck stays in the cohort. Later-added deadlines stay outside the cohort. A changed date appears in `current_due`.
- An exact completion establishes one finish wave. A bounded completion meets a deadline when its latest possible finish is on or before the due wave. It misses when its earliest possible finish is later. A straddling interval leaves the result indeterminate.
- A task-specific report that work remained at the end of its due wave or later establishes a miss with an open upper delay bound. An earlier unfinished report, an acceptance decision alone, or advancement of the global calendar cannot establish completion by the due date. A missing bound is returned as JSON `null`.
- A changed prerequisite or retracted output in the task's original dependency chain makes the original delivery ambiguous. An ordinary later report that reopens a completed output or adds effort after completion also breaks continuity. The result identifies the first effective break. A fresh report about replacement work cannot grade the original commitment. To inspect the evidence before rework, pin that earlier revision. An explicit amendment corrects the latest report at its original wave.
- Restoring a revision discards the bypassed decisions for this calculation. Restoring before the commitment leaves that anchor off the effective history and all its verdicts indeterminate. Other scenarios and later revisions do not contribute. Revision checks and snapshot digests assume a trusted local workspace and do not authenticate operator testimony.

The report gives counts for met, missed and indeterminate commitments. It assigns no score to missing evidence. Comparing two revisions reads their effective local history and the relevant observation snapshots, so long histories take longer than a single-snapshot forecast.

## Check selected promises

Add `--require-met approval --require-met review` to the revision 11 example.
Approval met its original date. Review finished one wave late, so the command
returns 1 and lists `review` in `unmet_commitments`. The complete cohort and
evidence remain in the report. Indeterminate outcomes also fail the check.
Repeat the option for distinct outstanding commitments at the anchor revision.
Unknown and duplicate selections are errors. With no selections the command
still reports the evidence without enforcing a verdict.
