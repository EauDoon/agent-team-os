# Evidence, review and connection records

Use a record when a later decision depends on it. Copy the template into the
user's project, fill it in and check it. A passing check means the record is
consistent. It does not mean the claims are true.

## Evidence ledger

Use one when several outputs rest on the same sources. Copy
`templates/evidence-ledger.json`. Give each source a locator, a revision and the
date it was inspected as DD-MM-YYYY. Give each claim one status:

| Status | Needs |
| --- | --- |
| `supported` | At least one inspected source |
| `conflicting` | Both sources and a next step |
| `unsupported` | A next step |
| `assumption` | A label that stays with it in the final answer |

```sh
python3 SKILL_FOLDER/scripts/check.py evidence ledger.json
python3 SKILL_FOLDER/scripts/inspect_records.py evidence ledger.json --require-claim CLAIM_ID
python3 SKILL_FOLDER/scripts/inspect_records.py evidence ledger.json --changed-source SOURCE_ID
```

The second command exits 1 when a claim you depend on is not ready. The third
lists the claims to inspect again after a source changes.

## Audit closure

Use one when a review must be tied to the exact revision you deliver. Copy
`templates/audit-closure.json`. Name the target revision, the author and a
different auditor. Give every finding an owner and evidence.

```sh
python3 SKILL_FOLDER/scripts/check.py audit audit.json
python3 SKILL_FOLDER/scripts/inspect_records.py audit audit.json --target-revision REVISION --require-ready
```

A finding is resolved only after a recheck of that revision. `pass` fails while a
blocking or material finding is open. A new revision needs a new recheck.

## Check the handoffs you sent

If you exchange handoffs as connect messages, compare them with the plan:

```sh
python3 SKILL_FOLDER/scripts/inspect_records.py dispatch plan.json handoff-1.json handoff-2.json --accepted ID
```

It confirms that each handoff carries its approved brief unchanged, to one
owner, after its dependencies were accepted.

## Work with another agent system

The connect format defines a request, a response, a handoff, a status and a
result. Read the [connect specification](https://github.com/EauDoon/agent-team-os/blob/main/connect.md)
first. Agree on the version with the other side, then compose and check:

```sh
python3 SKILL_FOLDER/scripts/author.py request --version agent-team-connect/v0.2 --from initiator --to orchestrator --message-id m1 --correlation-id task1 --objective "The outcome." --completion-test "What proves it." --require bounded-scope --output request.json
python3 SKILL_FOLDER/scripts/check.py connect request.json
python3 SKILL_FOLDER/scripts/inspect_records.py connection request.json response.json handoff.json status.json result.json --require-closed
```

`author.py --help` lists the other message types. The last command checks a
finished exchange. These commands write or read local files. Delivery, authentication and
permissions stay with your transport and host.

## More tools in the source repository

The [repository](https://github.com/EauDoon/agent-team-os) also has a planner for
staffing and deadlines, packets with receipts and the conformance suites. None of
them is needed for the steps in `SKILL.md`.
