# Sign off a group of completed outputs

Use a collective signoff when an operator must approve a set of outputs together. Individual approvals create a revision after each output. If a later member has a blocking exception, a child of an earlier member may already have passed its dependency gate. A collective decision commits the entire selected set in one revision.

## Rehearse the approval

Start with a fresh local database in the checkout or extracted kit. In this fictional package review, the criteria note requires the approval note. The review requires both the approval note and the build materials.

```sh
python3 scripts/planner.py signoff.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Open synthetic package review"
python3 scripts/planner.py signoff.sqlite depend criteria --on approval --expect 1 --actor lead --reason "Criteria use the approved note"
python3 scripts/planner.py signoff.sqlite depend review --on approval --on build --expect 2 --actor lead --reason "Review both approved outputs together"
python3 scripts/planner.py signoff.sqlite observe examples/signoff-completion.json --expect 3 --actor recorder --reason "Record both completed outputs"
python3 scripts/planner.py signoff.sqlite review-acceptance approval build --revision 4 > signoff-review.json
python3 -m json.tool signoff-review.json
```

Read the output contracts, evidence requirements and observations for both members. The approval note finished at wave 1. Build finished by wave 2 and its exact finish is unknown. Both have zero remaining work and can be signed off at the current wave, 2. The preview lists `criteria` and `review` under `newly_dependency_ready`.

## Find completed work and plan a downstream signoff

```sh
python3 scripts/planner.py signoff.sqlite acceptance-queue --revision 4
python3 scripts/planner.py signoff.sqlite signoff-for review --revision 4
```

The queue lists unaccepted observations with zero remaining work. It
separates blocked outputs from eligible ones. Each release list assumes
approval of just that output. In this example approval alone releases
criteria. Build alone releases nothing.

For a downstream assignment, `signoff-for` selects its direct unaccepted
prerequisites. With two or more, the nested review matches the explicit
cohort review, including the digest. Check `target_released` as well as
the cohort status because the downstream assignment can have its own hold.
One eligible prerequisite calls for individual review. Neither a singleton
nor an empty selection produces a collective review. Both commands leave
the workspace unchanged. Inspect the actual evidence before approving.

The operator checks the actual outputs against the named contracts separately. The planner records the supplied observations and signoff. It does not inspect the deliverables, verify staff identity or launch work. Dependency readiness concerns accepted prerequisites and outstanding holds. Staffing and calendar availability are separate checks.

After reviewing the saved JSON, use its digest. The following shell example reads the digest from the same file the operator inspected.

```sh
token=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["review_sha256"])' < signoff-review.json)
python3 scripts/planner.py signoff.sqlite accept-batch approval build --expect 4 --review-sha256 "$token" --actor lead --reason "Reviewed both outputs and their recorded evidence"
python3 scripts/planner.py signoff.sqlite history --limit 1
python3 scripts/planner.py signoff.sqlite show --revision 5
```

The acceptance receipt records the reviewing revision, common acceptance wave, selected assignment IDs and their observation hashes, the reviewed snapshot hash, the review hash and newly dependency-ready assignments. The hash for each observation covers its normalized contents at the pinned snapshot. Use the reviewed revision to retrieve those contents. The digest binds the plan, scenario, revision and cohort. Reordering the same IDs gives the same review. Matching hashes establish content agreement and do not authenticate a person.

## Recover and test a blocked signoff

Restore revision 4 to return both outputs to their prior acceptance state. The earlier decision remains in history. Its portable forecast uses the existing acceptance operation. Workspace and portable formats stay readable by the released 2.9 planner and recipient.

```sh
python3 scripts/planner.py signoff.sqlite restore 4 --expect 5 --actor lead --reason "Rehearse a withheld approval"
python3 scripts/planner.py signoff.sqlite open build materials-hold --owner lead --expect 6 --actor lead --reason "Build evidence requires clarification"
python3 scripts/planner.py signoff.sqlite review-acceptance approval build --revision 7
```

Build now lists the `held` blocker. Approval has none. The review reports `blocked` and an empty release list. An attempted collective signoff at revision 7 fails and leaves revision 7 intact. Resolve the exception, review the new revision and use its new digest for a subsequent decision. A stale revision, a mismatched digest, a duplicate ID or an invalid member also leaves the entire cohort unchanged.

Select 2 to 64 distinct known assignments. Each needs a recorded completion with zero remaining effort, current evidence after dependency changes, and prerequisites already accepted before the decision. An output accepted earlier is ineligible for a new collective signoff. Use the existing single-output `accept` command when that is the intended decision.
