# Inspect records before the next decision

## Read a failure reason

Every inspection that cannot run prints `ok: false`, the unchanged generic
`error` and exit status 1. When a documented rule failed, the output also
carries `reason`, fixed tool text naming the rule, such as
`unknown accepted assignment`, `accepted assignments must include their
accepted dependencies`, `date must use DD-MM-YYYY` or
`record does not conform`. A non-conforming record adds `failures`: up to 20
schema diagnostics in the JSON-path form `scripts/check.py` prints, with every
field name the schema does not declare shown as `*`. Semantic rule diagnostics,
which can quote record IDs, are left to `scripts/check.py KIND FILE`.

Neither key ever contains input values, argument text or file paths. An
unreadable or oversized file, invalid JSON and other I/O failures keep the
generic `error` alone. Match on `reason`, not on `error`, to tell the rules
apart; the [troubleshooting table](operator-quickstart.md#troubleshooting)
maps the common ones to a correction.

## Check a whole connection

```sh
python3 scripts/inspect_records.py connection request.json response.json handoff.json status.json result.json --advertise bounded-scope --advertise evidence-trace --require-closed
```

Give the connect message files in delivery order: at most 256 files and 8 MiB
in total, each at most 1 MiB. Every message must conform to its declared
version first; the lifecycle rules run only when all of them do. A delivery
whose `message_id` and JSON content repeat an earlier one is listed under
`redelivered` and skipped. The rules, each with its source:

- R1. Every message conforms to its declared version
  ([connect.md](../connect.md#agent-team-connect), "A message must validate
  against its declared version").
- R2. One `connect_version` per connection. This interprets the versioning
  rules; [`handoff`](#compare-a-handoff-and-a-response-envelope) applies the
  same check to a pair.
- R3. One `correlation_id` per connection
  ([lifecycle](../connect.md#connection-lifecycle)).
- R4. A repeated `message_id` with different content is a conflict
  ([handoffs](handoffs.md), step 4).
- R5. Exactly one request, and it is the first message. Its `from` is the
  initiator and its `to` is the Orchestrator
  ([participants](../connect.md#participants)).
- R6. The single response directly follows the request and goes from the
  Orchestrator to the initiator (lifecycle step 2).
- R7. An accepted response carries `negotiated_capabilities`, sorted, holding
  every required capability and only offered or required ones
  ([negotiation](../connect.md#capability-negotiation)). With `--advertise`,
  a response must equal the rules' reply exactly, except that a refusal for
  another reason, such as a scope conflict or an authorization gap, is allowed
  when every required capability is advertised. It is recorded as the
  `non_capability_refusal` observation; a refusal that names missing
  capabilities the advertised set supplies fails.
- R8. Only redeliveries may follow a refusal (lifecycle diagram).
- R9. Every handoff comes from the Orchestrator (lifecycle step 3).
- R10. Every status goes to the Orchestrator from the recipient of an earlier
  handoff (participants table and lifecycle step 4). This attributes a status
  to a recipient, not to a specific handoff.
- R11. At most one result, from the Orchestrator to the initiator, and it is
  the last message (lifecycle step 5).
- R12. The result envelope `capabilities`, compared as a set, equals the
  negotiated set; it may be omitted only when that set is empty
  ([versioning](../connect.md#versioning-and-compatibility)). The 0.6.0
  result example broke this rule.
- R13. With `--require-closed`, the exchange ends in a refusal or a result.

Observations never fail the check. `open_handoffs` names recipients whose last
status is neither `done` nor `blocked` when the result arrives;
`satisfied_with_open_gaps` flags `request_satisfied: true` while a recipient's
last status is `gap` or `blocked`; `gap_without_decision` flags a `gap` status
without a `decision_needed` ([rejections and errors](../connect.md#rejections-and-errors-consumer-ux)).
`sent_at` is not judged.

The output reports the participants, the negotiated set, each handoff with its
recipient and role, whether the connection is `closed`, `request_satisfied`,
`failure_count` and the first 32 failures, each with its rule, position and
`message_id`. Exit status is 0 when the exchange conforms and 1 otherwise; an
unreadable file or a broken limit exits 1 with the generic input error and a
`reason`. The report establishes order and envelope consistency only. It does
not bind a status to a handoff, authenticate senders, prevent replay or grant
access. The [connection conformance suite](../conformance/connection/README.md)
pins the rules for other implementations.

## Compare a handoff and a response envelope

Run `python3 scripts/inspect_records.py handoff handoff.json response.json`.
Both messages must conform, share a version and correlation ID, reverse sender
and recipient, and use distinct message IDs. `contract_valid`, top-level `ok`
and exit status 0 mean only that these envelope checks passed. A mismatch
returns exit status 1 with `contract_valid: false` and the failures.

`recorded_acceptance` copies the response payload's `accepted` value even when
the envelopes mismatch. It is a recorded connection claim, never acceptance of
the supplied handoff. A refusal preserves its reason and next step.
`handoff_binding` is always `"unverified"`: both wire versions allow multiple
handoffs under one correlation ID, and responses identify no handoff message.
For example, `h1` and `h2` can share endpoints and correlation `c1`; a response
`r1` can pass the envelope checks with either handoff without establishing
acceptance of either one.

The new 0.4.0 inspection output has no inferred `accepted` field. Machine
consumers must treat `recorded_acceptance` as response data and must not release
dependent work from it, `contract_valid`, `ok` or exit status alone. Follow the
[handoff acceptance workflow](handoffs.md) to inspect and accept the exact
assignment and output revision. This command checks local bookkeeping only;
transport authentication, replay protection and real permissions remain external
duties. The v0.1 and v0.2 wire schemas are unchanged.

## Compute a capability negotiation

```sh
python3 scripts/inspect_records.py negotiate request.json --advertise evidence-trace --advertise bounded-scope
```

The request must be a conforming connect `request` under its declared version.
Repeat `--advertise` for each capability the Orchestrator advertises; tokens
must be unique, lowercase and hyphen-separated. The command applies the
[negotiation rules](../connect.md#capability-negotiation) and reports
`missing`, the sorted `negotiated` set and the exact `response_payload`, which
is checked against the declared version's response schema. Missing
capabilities are sorted and joined with a comma and a space in both refusal
fields. An accept and a refusal both exit 0; an invalid request, a non-request
message or a malformed token exits 1 with the generic input error and the
`reason` that names it (see [failure reasons](#read-a-failure-reason)).

The result is a decision only. The command sends no response, grants no
permission and does not record the negotiated set anywhere. To write the
response message itself, use
[`author.py response`](authoring.md#response), which applies the same rules to
a v0.2 request. The
[negotiation conformance suite](../conformance/negotiation/README.md) pins the
same rules for other implementations.

## Inspect dependency readiness

Show dependency stages and which assignments have accepted inputs:

```sh
python3 scripts/inspect_records.py plan templates/routing-plan.json
python3 scripts/inspect_records.py plan templates/routing-plan.json --accepted requirements
```

The fictional plan first makes requirements ready, then construction, then
review. `--accepted` is an explicit operator assertion, not a claim inferred from
a worker's completion status. Repeat it for each accepted assignment. Unknown,
duplicate or dependency-inconsistent accepted IDs fail the inspection.

Output includes deterministic stages, ready and waiting assignments, missing
accepted dependencies and any declared concurrency limit. Ready means only that
the supplied dependency assertions are sufficient. Scope, permission, capacity
and output acceptance still need the operator's review. The command never
dispatches work or writes acceptance state. Both script and module invocation
are supported, with JSON output and exit status 0 for success or 1 for invalid
input.

`ready_batches` groups currently ready IDs alphabetically into batches no larger
than the declared `max_parallel`. With no concurrency budget it is `null`,
not an assumed unlimited batch. Empty readiness produces no batches. These
are review suggestions, not a scheduler or a claim that capacity is available;
finish or stop existing work and inspect actual tool limits before dispatch.

When an accepted output changes, repeat `--accepted` for the original accepted
set and pass `--invalidate ID`. Inspection removes that acceptance and all
accepted downstream dependents before recomputing readiness. `invalidated`
lists the resulting recheck scope. Unknown, duplicate and unaccepted seed IDs
fail. No saved plan or acceptance record is rewritten.

Use `plan FILE --blocked requirements` to identify a blocked assignment and all
its transitive dependents. Repeat the flag for multiple blockers. Blocked work
cannot appear ready; an accepted assignment cannot also be blocked. These are
operator assertions for inspection and never change execution state.

## Check dispatched handoffs against the plan

```sh
python3 scripts/inspect_records.py dispatch templates/routing-plan.json requirements-handoff.json build-handoff.json --accepted requirements
```

The approved routing plan is the scope a delegated role may receive: one brief
and one owner per output, released in dependency order. This command checks
the handoffs actually sent against it. The plan must conform, and `--accepted`
and `--blocked` follow the same rules as [`plan`](#inspect-dependency-readiness).
Every message must be a conforming connect handoff; at most 256 files and
8 MiB in total. Identical redeliveries are skipped, and a reused `message_id`
with different content fails.

To check a specific batch before moving on, add `--require-ready-batch 1`.
Use the one-based position in the current plan inspection's `ready_batches`
with the same accepted and blocked assignments. The budget must define
`max_parallel`. Check `batch_coverage.missing` for gaps. A missing handoff
in another batch has no effect on this check.

To check workload, add `--recipient-limit 2`. The report lists open
assignments by recipient and names recipients over the limit. Redelivery
and repeat messages for the same assignment count once. Accepted work
drops out. Either check can fail the command with exit 1 while the handoff
contract itself remains valid. Neither option sends messages or starts work.

Add `--schedule` to `--recipient-limit 1` to see how to stagger the open
handoffs without changing owners. The plan must define `max_parallel`.
Read `dispatch_schedule.waves` in order. Each wave lists the assignment IDs
that can fit together under both limits. Look up their owners in `recipients`.
The model uses the fewest equal waves and assumes each wave finishes before
the next. Missing handoffs remain in `undispatched_ready`. Accepted work
drops out and invalid handoffs produce no schedule. An overloaded recipient
still causes exit 1 until the actual open load falls within the limit.

A handoff binds to the assignment whose `brief` equals its `role_brief`
exactly. `role_brief_version` is ignored on both sides; every other field,
including `prohibited_actions`, counts. The inspection fails when:

- the brief matches no planned assignment, as when its access scope was
  widened after approval. `candidates` lists each assignment with the same
  role and its `differing_fields`: field names only, never values;
- the brief matches more than one assignment, because the plan repeats a brief;
- one assignment is handed to more than one recipient, which gives one output
  two owners ([connect.md](../connect.md#design-principles),
  [routing plans](routing-plans.md));
- an assignment is dispatched before every dependency is in `--accepted`
  ([handoffs](handoffs.md), step 3: release dependent work only after the
  output it needs is accepted);
- an assignment is dispatched while it is in `--blocked`.

Observations never fail the check: `redispatched` marks a second handoff of an
assignment to the same recipient under a new message ID, and `already_accepted`
marks the dispatch of an assignment whose output is already accepted.
`undispatched_ready` lists ready assignments with no handoff. Exit status is 0
when every handoff matches the plan and 1 otherwise. A matching brief shows
only that the dispatched scope equals the approved plan scope. The command does
not authorize or start work, authenticate senders or enforce the scope.

## Review a revised plan

```sh
python3 scripts/inspect_records.py compare-plans accepted-plan.json revised-plan.json
```

The comparison validates both plans, then reports added/removed assignments,
write resources and dependencies, changed brief fields and output ownership,
and changed objectives or budgets. Reordering assignments is not a change.
Resource names use the validator's case, Unicode and separator normalization. Natural
language scope is shown as before/after text; the tool cannot decide whether a
rewrite grants permission or is semantically equivalent. Review changed scope
and stop obsolete owners before resuming work under a revised plan.

`recheck_assignments` includes surviving changed assignments and transitive
dependents in either the old or new dependency graph. Removed inputs still
trigger rechecks of their former consumers. Global objective, completion or
budget changes conservatively flag every surviving assignment. This is an
impact review queue, not automatic rejection of previously accepted work. Adding or removing
the optional fixed v0.1 role-brief marker remains visible as a record difference,
but alone does not change scope or invalidate accepted work.

### Explain a plan revision and forecast its effect

```sh
python3 scripts/inspect_records.py compare-plans original.json revised.json --accepted requirements --accepted build --explain-rechecks --capacity-impact
```

Use `--explain-rechecks` to trace each surviving item in the recheck queue
to changed assignments, including upstream work in either version. A removed
dependency can still explain a recheck. Changed plan-wide fields apply to
every surviving assignment and are listed separately in `plan_fields`.

Use `--capacity-impact` to compare the remaining schedules. Each uses its
own plan's parallel cap and one wave per task. The original uses the
supplied acceptances and the revision keeps only unaffected ones. The
report identifies entries and departures, gives both finish waves and
shows the signed shifts for tasks present in both schedules. Positive
shifts mean later completion. A forecast does not start any work.

Use `compare-plans old.json new.json --max-task-delay 0` to catch an
individual output moving later even if the overall finish stays the same.
The command includes the capacity comparison. It exits 1 and lists the
before and after waves in `task_delays` when a surviving assignment exceeds
the nonnegative tolerance. A delay exactly at the limit passes. A reopened
acceptance starts from wave zero. Added or removed assignments have no
paired finish and remain visible in the plan comparison.

## Trace changed evidence to affected claims

```sh
python3 scripts/inspect_records.py evidence templates/evidence-ledger.json --changed-source brief-a
```

The report maps sources to claim IDs and lists unresolved claims, assumptions,
unused sources and claims affected by the explicitly named source changes.
Repeat `--changed-source` for multiple sources, or omit it for a coverage view.
Unknown or duplicate source IDs fail. An affected supported claim is flagged
for reinspection, not silently relabeled unsupported. The ledger stays unchanged;
the operator must inspect the new evidence and revise claims deliberately.

Add `evidence FILE --as-of 12-09-2026 --max-age-days 2` for reproducible date
review. Dates use DD-MM-YYYY, both options are required, and age equal to the
limit remains current. Older, future and unparseable inspection dates are
separate lists and their claims enter `affected_claims` via `review_sources`.
`changed_sources` still means only explicitly named changes. With no date
options, `freshness` is `null`. No system clock, source retrieval or implicit
freshness policy is used; by default, success means the inspection ran, not fresh evidence.

Add `--require-current` to those two date options to get exit 1 if there are no
sources or any inspection date is stale, unknown, or future. The JSON report
retains the per-category findings and adds `all_source_dates_current`. A pass
covers recorded dates only, not claim support or source truth.

Use `--expiring-within 7` alongside the date and maximum age to plan
next week's rechecks. The first stale day is one day past the age limit.
The forecast lists currently dated sources by days remaining, then ID,
with the claims using each one. It leaves today's readiness unchanged.

For a handoff, run `evidence ledger.json --as-of 11-09-2026 --max-age-days 2
--require-claim support-hours --require-through 12-09-2026`. A source
inspected on 9 September still passes on the 11th and needs refreshing
on the 12th. The command exits 1 if any selected claim fails today or
a cited source expires by the handoff. Today's readiness stays visible.
`refresh_plan` includes overdue sources and upcoming refreshes in deadline order,
with only the selected claim IDs. Zero means the source first became stale today.
A negative value counts days past that point. Earlier handoffs are invalid. A separate
`--expiring-within` forecast still covers the whole ledger.

For claims that need several source locations, add `--min-locators 2`
to `--require-claim ID`. Each selected claim must meet the minimum
and still pass the existing support and reinspection checks. Locator
strings are compared exactly after trimming outer whitespace. Empty
strings do not count. Distinct locations cannot establish independence.

Compare two saved ledgers with `compare-evidence old.json new.json`. The report
lists added, removed and changed sources and claims, ignoring record and source
reference order. `recheck_claims` links changed source metadata to surviving
claims from either snapshot, plus new or edited claims. Source locator,
revision and inspection-date changes all count. No referenced source is opened.

Add `--preserve-locators 2` to that comparison to catch a change from
two or more distinct locations to fewer than two on a claim that stays
supported. The command exits 1 and lists before and after counts in
`locator_losses`. An equivalent replacement or an existing shortfall
passes this check. Combine it with `--fail-on-support-loss` to cover
removed or downgraded claims too.

## Inspect audit remediation and stale closure

```sh
python3 scripts/inspect_records.py audit templates/audit-closure.json
python3 scripts/inspect_records.py audit templates/audit-closure.json --target-revision fictional-tool-r3
```

The severity-ordered queue names each open or stale finding, its owner, evidence
and next action. Resolved findings become recheck work when the requested target
revision differs. Accepted risks stay visible separately. A pass recommendation
with an unresolved significant finding returns `ok: false` and exit status 1
while retaining the actionable queue. Structurally malformed reports receive
the generic input error with `reason: "audit report shape is invalid"` and the
masked schema `failures`. `closure_ready` refers only to supplied bookkeeping;
the command does not independently verify the artifact or authorize release.

Use `audit FILE --owner maker` to give one recorded owner their remediation
queue and accepted risks. Unknown or blank owners fail rather than silently
returning no work. `total_remediation_count`, contract failures, exit status and
`closure_ready` still reflect the complete report, so filtering cannot hide a
blocking finding owned by someone else.

Use `audit FILE --owner maker --require-clear` before handing off an
owner's work. An empty filtered queue passes only if the report is valid.
Other owners may still have work. Add `--require-ready` to require both
the personal check and global closure. A different target revision can
reopen an owner's work even when the recorded report passed.

Use `audit FILE --require-ready` for a sign-off check. The command exits 1
when the full report fails closure readiness, including a valid `revise` or
`blocked` recommendation or a different requested revision. It retains the
inspection and the owner filter applies only to the two lists. The global
`outstanding_by_owner` count groups remediation by owner and severity. An
accepted material or blocking risk under `pass` appears in the queue with
`review-significant-risk` and remains in the accepted-risk list.

Run `python3 scripts/inspect_records.py compare-audits previous.json current.json`
to trace removed findings, newly added findings, and edits to the owner,
severity, disposition or evidence under a stable ID. The comparison lists
changed report-level fields, reports closure readiness for each snapshot and
rejects ambiguous duplicate finding IDs. A removed finding still needs review.
Successful comparison means both snapshots could be compared.

Review `remediation_changes` to hand off work across snapshots. It lists
the tasks that entered the queue, left it or changed owner, severity or
action while outstanding. Each snapshot uses its own target revision, so
an unchanged row can enter the queue. An item that left has its latest
disposition or null if removed. Leaving the queue alone does not establish
resolution.

## Model capacity without dispatching work

Run `python3 scripts/inspect_records.py capacity templates/routing-plan.json --workers 2 --focus build`.
Repeat `--accepted ID` and `--blocked ID` to model a checkpoint, using the normal
plan validator. Accepted dependencies are satisfied; a held assignment and all
its dependents are excluded, never silently counted as completed.

The report gives one deterministic critical path and all zero-slack assignments,
per-assignment slack, a lower bound, a feasible worker-limited schedule, idle
worker slots, and a small worker-count sensitivity table. It also identifies
redundant direct edges, the downstream impact of each held task, workload by
role, and the upstream prerequisites and dependent deliverables of a selected
assignment. Budget headroom assumes one unit per original assignment after the
review reserve. Specifying more workers than the declared cap only models a
counterfactual and is flagged. Work is modeled in equal waves, not hours;
different durations, human availability and exhausted retry budgets are unknown.

## Keep earlier remediation work in view

Run `python3 scripts/inspect_records.py compare-audits previous.json current.json --require-tracked`
to find work that disappeared between reviews. Each earlier queue item must
still have a finding with the same ID, even if the owner or disposition changed.
Missing items return exit 1 with the previous owner, severity and action in
`untracked_findings`. The queue includes stale resolutions. A formerly resolved
item with current evidence can disappear without failing this check.
Use `audit --require-ready` separately to check current closure.

Use `compare-audits previous.json current.json --fail-on-reopen` to find
earlier resolutions that need attention again. A changed target revision
can return a resolved finding to the queue even if its row is identical.
The command exits 1 and lists each such ID, current owner, severity and
next action in `reopened_findings`. A new ID, an earlier accepted risk or
an item already awaiting work does not trigger this check. Combine it with
`--require-tracked` to check for missing work in the same comparison.

Use `compare-audits previous.json current.json --fail-on-escalation` to check
work pending in both reports. A rise from minor to material or blocking, or from
material to blocking, exits 1. The `escalated_findings` list pairs the earlier
and current owner, severity and action. A new item or a reassignment alone
does not count as a severity increase.

## Replan after a correction

```sh
python3 scripts/inspect_records.py capacity templates/routing-plan.json --accepted requirements --accepted build --invalidate requirements
python3 scripts/inspect_records.py capacity templates/routing-plan.json --blocked requirements --blocked build --release-impact
```

The first command reopens requirements and its accepted dependent build.
Both appear in `invalidated`. All three tasks return to the schedule, one
per wave. Repeat `--invalidate` for distinct accepted IDs. A separate hold
on reopened work keeps it out of the schedule.

The second command models lifting each named hold independently. Lifting
build alone frees nothing because requirements remains blocked. Lifting
requirements alone makes only requirements ready. Read `returns_to_scope`
for all tasks freed from holds, including those still waiting for prerequisites.
`immediately_ready` includes only those whose dependencies are already
accepted, before applying a worker limit. The original schedule stays intact.
Neither command changes the plan or dispatches work.

Add `--focus review` to the second command to see which holds must lift
together. The `focus_release` report names the holds on that assignment and
its prerequisites, keeps unrelated holds in place and replays the schedule
with the same worker setting. In this example both holds must lift for
review to finish in wave three. Wave zero means the output was accepted.
The replay predicts a feasible schedule under the unit-wave model.
