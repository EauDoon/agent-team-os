# Recall an earlier collective signoff

A signoff can have descendants that have already passed review. Other outputs can also have been approved in the meantime, even in the same later batch as one of those descendants. Recall the original decision to withdraw its still-effective approvals and review the current downstream impact. This preserves subsequent work outside that dependency chain.

## Review the consequences

Start in a fresh directory with the checkout or extracted kit. Approval and build jointly release review. Criteria is independent. The later report records review finishing at wave 3 and criteria at wave 4.

```sh
python3 scripts/planner.py recall.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Open fictional package review"
python3 scripts/planner.py recall.sqlite depend review --on approval --on build --expect 1 --actor lead --reason "Review uses both outputs"
python3 scripts/planner.py recall.sqlite observe examples/signoff-completion.json --expect 2 --actor recorder --reason "Record original completions"
python3 scripts/planner.py recall.sqlite review-acceptance approval build --revision 3 > first-review.json
python3 -m json.tool first-review.json
first=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["review_sha256"])' < first-review.json)
python3 scripts/planner.py recall.sqlite accept-batch approval build --expect 3 --review-sha256 "$first" --actor lead --reason "Approve the two original outputs"
python3 scripts/planner.py recall.sqlite observe examples/signoff-followup.json --expect 4 --actor recorder --reason "Record later completions"
python3 scripts/planner.py recall.sqlite review-acceptance review criteria --revision 5 > later-review.json
python3 -m json.tool later-review.json
later=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["review_sha256"])' < later-review.json)
python3 scripts/planner.py recall.sqlite accept-batch review criteria --expect 5 --review-sha256 "$later" --actor lead --reason "Accept both later results"
python3 scripts/planner.py recall.sqlite staff Maker 0 --expect 6 --actor lead --reason "Record revised staffing"
python3 scripts/planner.py recall.sqlite deadline criteria 9 --expect 7 --actor lead --reason "Save the separate follow-up date"
python3 scripts/planner.py recall.sqlite review-recall 4 --revision 8 > recall-review.json
python3 -m json.tool recall-review.json
```

The review names the original cohort, identifies three acceptances to remove and lists three observations that will require rechecking. Approval, build and review are affected. Criteria keeps its acceptance from the same later signoff as review. Its date and the saved staffing decision survive.

## Record and recover the decision

Inspect the review, then use its digest with the same destination revision. To retain access with an earlier planner, take a closed-database backup **before** the first committed recall.

```sh
recall=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["review_sha256"])' < recall-review.json)
python3 scripts/planner.py recall.sqlite recall-signoff 4 --expect 8 --review-sha256 "$recall" --actor lead --reason "Original material requires renewed review"
python3 scripts/planner.py recall.sqlite show --revision 9
python3 scripts/planner.py recall.sqlite history --limit 1
python3 scripts/planner.py recall.sqlite restore 8 --expect 9 --actor lead --reason "Return to the verified pre-recall exercise state"
python3 scripts/planner.py recall.sqlite review-recall 4 --revision 10
```

A successful recall commits one revision. It clears affected acceptance dates and marks existing affected observations for recheck. The effort already reported stays in the record. At the restored revision the original signoff becomes effective again. The earlier recall remains available at revision 9.

## Refuse a replacement approval

Use a fork of the original signoff to exercise a replacement at the same calendar wave. The fork has its own revision numbers. Identify the signoff in its parent with `--source-scenario baseline`.

```sh
python3 scripts/planner.py recall.sqlite fork replacement --revision 4 --actor lead --reason "Rehearse a separate approval"
python3 scripts/planner.py recall.sqlite --scenario replacement retract build --expect 1 --actor lead --reason "Request a fresh decision for build"
printf '%s\n' '{"through_wave":2,"assignments":[{"id":"build","spent":1,"remaining":0}]}' > replacement.json
python3 scripts/planner.py recall.sqlite --scenario replacement observe replacement.json --expect 2 --actor recorder --reason "Recheck build at the same cutoff"
python3 scripts/planner.py recall.sqlite --scenario replacement accept build --expect 3 --actor lead --reason "Individually approve replacement build"
python3 scripts/planner.py recall.sqlite --scenario replacement review-recall 4 --source-scenario baseline --revision 4
```

Approval and build again show acceptance at wave 2. The review returns `superseded` and names build. Applying the original receipt would erase a separate decision. The write refuses the entire recall. A restore that discarded the original signoff, or a signoff in a sibling scenario, returns `outside_lineage`. A mismatched review digest or stale expected head also refuses the write.

## Evidence and compatibility

The planner reconstructs the original signoff from its prior snapshot and checks its receipt and resulting snapshot. It follows effective fork origins and restore targets and checks each member's continued acceptance. Scope and impact use the current dependency graph. The source and destination hashes identify recorded content. Evaluating the quality of the outputs remains the operator's responsibility.

Read-only reviews and refused writes preserve the workspace version. The first successful recall activates SQLite application format 5, including the existing case journal. Earlier planners explicitly refuse that workspace. The current planner reads formats 1 through 5. A planning restore preserves the database format and the intervening history. Use the pre-upgrade backup for an older reader.

A retrospective or export that uses a recorded recall first verifies its receipt and the applied change against the source signoff and the preceding destination snapshot. Portable ranges containing a recall use planning handoff v3. They include numeric cohort aliases. With adjacent frames, the recipient verifies precisely which acceptances and recheck flags changed. A range beginning at recall can verify the resulting snapshot and forecast only. The private source receipt and historical lineage remain in the local database. Earlier ranges retain their existing v1 or v2 format.
