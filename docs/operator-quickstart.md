# Operator quickstart

Use only the records the task needs. A simple self-contained task can stay solo
with a concise inline brief. The skill holds instructions and the few Python
tools they name. Every tool reads local files, checks records and prints results.
To go from a plan to finished briefs, start with [the plan board and
`team.py`](plan-board.md).

Use Python 3.11 or later; CI targets 3.11 and 3.14 on Linux and Windows. Creating
records, receipts, or reports uses exclusive same-directory hard links, so the
destination filesystem must support them (for example, a local NTFS or ext4
volume). Unsupported or restricted filesystems cause a controlled failure: no
partial destination record is published and a preexisting file is not replaced.
Choose another authorized local output directory with hard-link support. Do not
remove the exclusive-write protection or overwrite existing work to bypass it.

The [authoring commands](authoring.md) can create complete JSON briefs and
explicit v0.2 handoffs from supplied fields. They never infer an access scope or
send a message. Output files must be new.

## Before dispatch

1. Write the outcome, original acceptance criteria and exact permitted actions.
2. Review the [routing plan](routing-plans.md). Select solo or state a concrete
   delegation benefit, give each output one owner and order its dependencies.
3. Give each delegated role the [six-field brief](../templates/role-brief.md).
   Validate JSON briefs with `scripts/check.py brief` before dispatch.
4. If work is open-ended, define [execution limits](execution-budgets.md) and
   preserve review capacity. The checker does not enforce runtime limits.

The bundled plan is a complete fictional small-internal-tool example. Inspect it:

```sh
python3 scripts/check.py plan templates/routing-plan.json --json
python3 scripts/check.py evidence templates/evidence-ledger.json --json
python3 scripts/check.py audit templates/audit-closure.json --json
python3 scripts/inspect_records.py plan templates/routing-plan.json
python3 scripts/inspect_records.py evidence templates/evidence-ledger.json
python3 scripts/inspect_records.py audit templates/audit-closure.json
```

On Windows, use your verified Python launcher or interpreter in place of
`python3`. No install, account connection or network request is required.

## During work and integration

Carry source revisions and unresolved claims in an [evidence ledger](evidence-ledgers.md).
Accept dependent outputs using the [handoff receipt](handoffs.md). When a worker
reports completion, inspect the contracted artifact before releasing the next
stage. Keep partial results visible when a worker stops or scope changes.

Use [audit closure](audit-closure.md) for important work. Give the Auditor the
original criteria and exact output revision. Correct significant findings and
recheck the delivered revision. The final answer must state incomplete work and
unresolved risks even if a record passes structural validation.

Use [record inspection](record-inspection.md) to compare a revised plan, mark
explicitly accepted dependencies, or identify claims affected by a changed source.
For a related set of records, use a [packet](packets.md) and preserve checked bytes:

```sh
python3 scripts/packet.py templates/operator-packet.json --receipt packet-receipt.json
python3 scripts/packet.py templates/operator-packet.json --verify-receipt packet-receipt.json
```

That v0.1 example checks record conformance and byte consistency. For delivery
requiring named acceptance claims and a passing audit at the expected output
revision, use the [v0.2 closure packet](packets.md#require-evidence-and-audit-closure-for-a-revision)
and supply `--target-revision` during both receipt creation and verification.
The [fully synthetic walkthrough](closure-walkthrough.md) authors a brief and
handoff, checks evidence and audit records, and demonstrates rejection of
incomplete, stale and altered packets. It also runs from the extracted package.

## Evaluate and distribute

For measured comparisons, follow the [paired evaluation protocol](../evals/README.md).
Keep synthetic tool checks distinct from empirical results. Preserve failed and
interrupted runs, shared inputs and independent scoring evidence.

Before installation, [compare package bytes with reviewed source](package-verification.md).
The check, inspection and authoring tools never install the skill.
`scripts/install_skill.py` installs it only into a project you name, never
replaces an existing skill, and grants no permissions. Use `--host claude-code`
for Claude Code, which reads `.claude/skills`. Keep production access,
transport authentication and enforcement in the deployment environment.

## Troubleshooting

Inspection, authoring and evaluation failures print a fixed `reason` beside the
generic `error`; find the row for that reason. Run `scripts/check.py KIND FILE`
for the full diagnostics of a record that does not conform.

| Failure | Bounded correction |
| --- | --- |
| Unreadable JSON | Check UTF-8 encoding, unique keys, finite numbers and the 1 MiB limit. |
| Unknown contract field | Correct its spelling against the shipped schema; do not silently discard it. |
| Dependency cycle | Clarify which output must exist first; keep mutually dependent work with one owner. |
| Multiple write owners | Assign one owner and receive proposed changes from other roles. |
| Missing evidence reference | Add the inspected source or preserve the claim as unsupported. |
| Audit revision mismatch | Recheck the revision actually being delivered. |
| Incomplete evaluation pair | Retain the failed or interrupted row and mark unverified checks. |
| Archive mismatch | Stop installation and reconcile the reviewed source revision and archive. |
| `record does not conform` | Fix the listed `failures`, then rerun `scripts/check.py` for semantic rules. |
| `unknown accepted assignment` or `accepted assignments must include their accepted dependencies` | Assert only plan IDs, and accept each dependency before its dependents. |
| `date must use DD-MM-YYYY` | Write the date as day, month and four-digit year, for example `12-09-2026`. |
| `unknown task or wrong acceptance check count` | Record one check per acceptance criterion for every suite task. |

## Resume work after revising a plan

Use the IDs that were accepted in the earlier plan. Include all accepted
dependencies, even if a later edit removed them.

```sh
python3 scripts/inspect_records.py compare-plans before.json after.json --accepted requirements --accepted build
```

If the build task changed, `reopened_acceptances` lists it and any accepted
dependents. Removed IDs appear separately in `removed_acceptances`.
Read `current_plan.ready` for the next dependency-ready tasks and
`current_plan.accepted` for unaffected work. A plan-wide change reopens
all surviving acceptances. The preview neither edits the plans nor starts work.
