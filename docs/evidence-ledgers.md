# Carry evidence through integration

Use [the ledger](../templates/evidence-ledger.json) when several outputs depend
on the same evidence. It contains a fictional vendor comparison with a visible
contradiction, not verified vendor data.

```sh
python3 scripts/check.py evidence templates/evidence-ledger.json --json
```

To check the claims a decision depends on, run

```sh
python3 scripts/inspect_records.py evidence templates/evidence-ledger.json --require-claim support-hours
```

The supplied briefs conflict, so this example exits 1. Repeat `--require-claim ID`
for each distinct claim. A claim needs recorded support and no references flagged by
`--changed-source ID` or by the optional `--as-of DD-MM-YYYY --max-age-days N` check.
See `required_claims` for the status, flagged sources and next step. An unrelated
stale source matters only if you also request the whole-ledger `--require-current` check.

To compare revisions by claim ID, run

```sh
python3 scripts/inspect_records.py compare-evidence before.json after.json --fail-on-support-loss
```

The `support_changes` report separates removed supported claims, downgraded
claims and gains. A loss exits 1 even when another claim gains support.
A wording or source edit alone can still call for review in `recheck_claims`.
These decisions use the recorded statuses. They cannot verify the underlying sources.

For a decision that relies on a specific unchanged claim, run

```sh
python3 scripts/inspect_records.py compare-evidence before.json after.json --require-stable-claim support-hours
```

Repeat the flag for each needed claim. The command exits 1 for a missing,
unsupported, new or edited claim, or a change to its sources. Look at
`required_claims` for the recorded status, changed source IDs and next step.
An unrelated source edit does not stop the decision. Add
`--fail-on-support-loss` to check losses across the entire ledger as well.

Give every inspected source an ID, locator, revision, and inspection date. A
locator should identify the relevant section or record, not merely a homepage.
Record the revision actually inspected. Retain evidence privately where needed;
the ledger does not need copied confidential source text.

Give every decision-relevant claim an ID and status: `supported`, `assumption`,
`unsupported`, or `conflicting`. Link source IDs to the claim and explain the
reasoning. A supported claim needs a source. A conflicting claim needs both
sides and a next step. Unsupported claims need a next step and must not become
facts merely because another role repeats them. Assumptions stay labeled even
when they are useful for a conditional recommendation.

At integration, trace conclusions to claim IDs. Reopen affected claims when an
input revision changes. Record which conclusion changes if an assumption fails.
If a conflict cannot be resolved within scope, preserve it in the final answer
and name the decision needed. The checker verifies references and completeness;
the Auditor must inspect whether each source actually supports the claim.
