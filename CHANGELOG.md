# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), and the
package version follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Wire and schema versions such as `agent-team-connect/v0.2` are versioned
separately and pinned in `schemas/VERSIONS.md`.

GitHub Releases record published artifacts. A version in this source changelog
identifies the package built from that revision.

## [Unreleased]

### Added

- Compare saved progress by assignment and reopen accepted outputs together with their dependent work.
- Finish interrupted brief exports without replacing files. Require input locations before sending a batch with `briefs --require-inputs`.
- `AGENTS.md` tells a coding agent that changes this repository how much to test: the tests for its change while it works, then the full set once.
- Resume accepted outputs, input locations and sent briefs across commands. Use `status --explain ID` to see which outstanding prerequisites can start now.
- `team.py briefs --output-dir` names each brief that it did not save and the outputs that brief waits for, so that no agent is sent to a file that does not exist.

### Changed

- The skill runs a plan with less waiting and less repeated reading. The coordinator splits the work without reading every source, saves the briefs as files and sends their paths, starts each review beside the work that builds on the same output, and closes a review in one round of corrections. Agents that finished a different output can review, because they already know the shared sources. No agent reviews its own output.

### Fixed

- `team.py --resume` takes an `--accepted` ID that the progress file already holds. It stopped with `accepted assignment IDs must be unique strings`.
- `team.py status --strict` says when it did not save progress, and shows the notes that failed it when `--explain` is used too.
- The README creates the later progress file that its comparison example reads.
- The commitment outcomes guide said that all work reported complete at the commitment revision is excluded. Work with a pending recheck stays in the cohort, and the guide now says so.

## [2.10.0] - 2026-12-23

### Added

- Open the plan board, one offline page, to draw a routing plan, clear its checks, copy the ready briefs and mark outputs as accepted. It runs the same checks and writes the same brief text as the new `scripts/team.py`, which adds `status`, `briefs` and `board` commands.

- Start from one of three complete plans in `templates/plans/`.

- Install the skill for Claude Code with `scripts/install_skill.py --host claude-code`. The default stays `.agents/skills`.

- Set a maximum pause for split work and stop a paired evaluation on lost passes even when overall scores tie.

- Include overdue sources in handoff refresh plans and flag increases in severity for continuing remediation work.

- Fit interruptible work around existing commitments and preview the combined effect of clearing several owners' holds.

- Flag reopened findings across reviews and model the fewest waves needed to handle open assignments within each recipient's limit.

- Replay the combination of holds that blocks one assignment. Compare individual finish times against a delay tolerance across plan revisions.
- Check evidence through a handoff date and report when supported claims lose the required number of distinct locations.

- Report the fewest moves to restore packet order and group invalid records by repair step during receipt checks.

- Identify lost passes and unverified checks in paired evaluations and rank tasks by extra tokens and time.

- Check recipient claim requirements and cited source dates in operator packets.

- Check one owner for outstanding work and compare remediation queues across review revisions.

- Trace plan rechecks to upstream edits and forecast how a revision changes the remaining schedule.

- Check dispatch coverage for a ready batch and limit each recipient's open assignments.

- Forecast when source dates become stale and check the number of distinct source locations per required claim.

- Rebuild capacity after withdrawing acceptance and compare the work freed by lifting individual holds.

- Check selected original commitments against recorded work and identify lost remediation items across consecutive reports.

- Preview remaining accepted assignments and the next ready work across routing plan changes.

- Require selected claims and their supporting records to remain stable across ledger revisions.

- Find the smallest groups of due dates to renegotiate or the least common shift while protecting named deadlines.

- Recheck open effort cases against each original staffing calendar and flag shortages that return after resolution.

- Discover pending approvals and derive a collective review for a downstream assignment.

- Follow original due dates through a portable handoff and isolate the effect of edits on the same finish evidence.

- Plan weighted prerequisite windows for one target and compare the dependency bound with the scheduled finish using `target-timing`.

- Check support for named claims and flag lost support between evidence ledgers.

- Inspect spare workers and role limits in a future interval with `capacity-calendar`.
- Find continuous openings for simultaneous role requirements with `fit-work`.

- Compare the timing and availability of all incoming roles with `transfer-options`.
- Preview recoveries by exception owner and identify shared holds with `owner-impact`.

- Search for tolerable effort increases and for role outage dates that preserve deadlines and the selected finish target.

- Replay whole planning archives in `review_handoff.py --archive` and trace slips and recoveries with `--deadline-changes`.

- Review competing and matching edits against the original scenario with `review-fork`.
- Save up to 256 consecutive revisions as independently replayable handoffs with `handoff --archive`.

- Find the smallest workforce that can meet all outstanding deadlines with `deadline-staffing`.
- Review every hold blocking named tasks, its owner and the forecast after resolution with `preview-resolve --for-task`.

- Review effort changes together and record the exact set atomically with `preview-estimates` and `apply-estimates`.
- Screen saved scenarios for a finish target and preserved commitments with `shortlist`.

- Save every planning scenario, revision and effort case in a standalone workspace with `planner.py backup` while the original is open.

- Record a reviewed set of hold resolutions together with `planner.py apply-resolve`. A failed write leaves all selected holds open.

- Find the fewest workers forecast to finish by a target wave across handoff revisions with `review_handoff.py --finish-by`.

- Preview clearing holds and restoring staffing together in one planning handoff to see which tasks resume and which deadlines slip.

- Find overlapping scheduling blockers and all affected tasks across a handoff with `review_handoff.py --blockers`.

- Preview worker and role limits across a planning handoff with `review_handoff.py --preview-staffing`. See which tasks lose a schedule or miss a deadline.

- Preview how clearing holds affects staffing and deadlines directly from a planning handoff with `review_handoff.py --preview-resolve`.

- Apply reviewed worker, role and outage changes together with `apply-staffing`. A failed write leaves the previous plan intact.

- Review one role's peak staffing, scheduled effort and unscheduled tasks across a planning handoff with `review_handoff.py --role N`.

- Preview role outages and replacement windows together with staffing changes before recording a new calendar.

- Review one task and trace direct or inherited holds across a planning handoff with `review_handoff.py --task N`.

- Test the combined schedule and deadline effects of staffing several roles and changing the worker count with `preview-staffing`.

- Review lost approvals, work and reopened holds with `preview-restore`. Use its digest to restore only the reviewed snapshot from the reviewed state.

- Preview which tasks can resume and which deadlines slip when closing several exceptions together with `preview-resolve`.

- Find stale observations ready to report again with `review-rechecks`. See missing approvals, inherited holds and the effort allowed at the current cutoff.

- Compare two evidence revisions with `commitment-outcomes --since-revision` to find changed verdicts and delays even when the totals stay the same.

- Review deadline risks across a whole offline handoff with `review_handoff.py --deadlines`. Each dated task distinguishes forecasts from reported completion and shows the possible delay.

- Preview lost approvals, newly required work checks and schedule changes before changing prerequisites or retracting an output.

- Preview corrections to recorded work at the original report wave and require the reviewed file digest when amending a plan.

- Preview the scheduling and deadline effects of one effort estimate or a proposed cumulative work report against a saved planning revision. Recording an observation can require the exact input digest returned by its preview.

- [Recall a collective signoff](docs/signoff-recall.md) against its effective history. Preview downstream approvals and observations, then withdraw them together while preserving independent approvals and later planning decisions. The first committed recall activates workspace format 5.

- [Collective output signoff](docs/collective-signoff.md) pins completion evidence for a selected cohort and accepts every reviewed output in one guarded decision. Operators can inspect the downstream dependency gates that decision clears.

### Changed

- The skill folder now carries the tools, schemas, templates and board that its instructions name, so an installed copy works alone. `scripts/sync_skill.py` refreshes the copies and `scripts/validate.py` fails when one is stale. The instructions give a six-step workflow, wording advice for each field and a path for hosts without Python.

- The release workflow also accepts a tag that was created by publishing a release on the GitHub page. It then sets the notes and uploads the archive to that release.

### Fixed

- The authoring guide reused file names that earlier commands on the page had written, so its last example failed when followed from the top. A test now runs every command on that page.

- Staffing reconciliation now uses a corrected completion date even when repeated reports had placed the same finish earlier.

- Correcting a mistaken reopening back to the earlier effort restores the prior completion window and any exact finish.

- Correcting a cumulative report keeps the known finish and deadline outcome of work already reported complete at an earlier checkpoint.

- Planner previews and revision comparisons now show which completed assignments have uncertain deadline outcomes before and after a change.

- Reject unchanged saved estimates in `preview-effort` so previews agree with the corresponding `effort` decision at the same revision.

## [2.9.0] - 2026-12-01

- Preview and record an in-flight role transfer at a task-specific checkpoint. Retain earlier work attribution, existing assignment scope and the original roster. The [operator guide](docs/role-transfer.md) covers peer forecast changes, correction and recovery.
- Replay portable ranges containing a role transfer with stable numeric aliases and redacted vacant slots. The first local transfer activates workspace format 4 and preserves prior case decisions.

## [2.8.0] - 2026-12-01

- Track collective staffing discrepancies with a scenario-local case journal, named owners and immutable opening evidence. Case creation leaves task reports available for correction.
- Resolve a case only when the original cohort fits its pinned calendar, including documented corrections to zero. Preserve withdrawals separately and keep receipts across planning restores. The [operator guide](docs/effort-cases.md) covers upgrade, queue, correction and historical replay.

## [2.7.0] - 2026-12-01

- Reconcile cumulative work checkpoints against a pinned staffing calendar. Return a feasible assignment of worker-waves, or an exact shortfall with a maximum partial placement and capacity certificate.
- Follow amendments, restores and inherited fork history. The [operator walkthrough](docs/effort-reconciliation.md) compares three calendars, corrects one checkpoint and recovers its previous result.

## [2.6.0] - 2026-12-01

- Compare every outstanding due date at one revision with recorded work at a second revision of the same scenario. Retimed and cleared commitments retain their original dates.
- Report exact, bounded and unfinished evidence. Preserve uncertainty when a completion report spans the due date or rework breaks continuity. The [operator walkthrough](docs/commitment-outcomes.md) covers amendment, replay and recovery.

## [2.5.0] - 2026-12-01

- Review one revised deadline from a pinned direct fork against its original date and the current destination. The feasibility check uses the destination’s recorded staffing, work, prerequisites and peer commitments.
- Adopt a ready date with an expected destination revision. A single deadline history entry records the fork, source revision, original date, operator and checked schedule digest. The [operator guide](docs/date-adoption.md) covers conflicts and selective reversal.

## [2.4.0] - 2026-11-30

- Study the least postponement of one outstanding deadline inside a supplied window while protecting every other outstanding due wave. Return a checked schedule, the strongest rejected prefix and an explicit conclusion about whether the minimum is established.
- Reuse a complete protected-peer schedule when it already includes the target as a prerequisite. An inconclusive bounded search retains verified options without assigning a false minimum.
- The [operator walkthrough](docs/deadline-extension.md) covers a one-wave extension, a fixed peer that cannot be rescued, a guarded fork and restoration.


## [2.3.0] - 2026-11-30

- Check whether a schedule can meet all outstanding deadlines under the saved staffing and calendar. A feasible answer includes checked occupied waves. An infeasible answer identifies a necessary bound or an exhausted finite search.
- Test one more qualified role slot at the same total worker count. Recheck the original witness if the relaxed cap changes the ordinary forecast's priority order. Gates and search limits produce an explicit unknown result.
- The [deadline decision guide](docs/deadline-check.md) includes a uniquely feasible four-wave counterexample, an impossible serial chain, source material and an independent verification method.


## [2.2.0] - 2026-11-30

- Export a pinned range of one planning scenario as portable numeric evidence. A reviewer can recompute every forecast and compare revisions offline with the retained file digest. The operator can resolve task and role numbers through the private local lookup.
- Classify a bounded completion as certainly late when its earliest possible finish misses the deadline. Report the minimum and maximum delay and retain uncertainty about its exact value.
- The [planning handoff guide](docs/planning-handoff.md) documents the disclosure boundary, compatibility and independent verification procedure.


## [2.1.0] - 2026-11-30

- Record cumulative effort and remaining estimates across assignments in one operator checkpoint. Forecast only outstanding effort against fixed-calendar outages and deadlines.
- Review completed work before accepting it, distinguish observed completion bounds from confirmed dates, amend an observation and preserve variance against the original estimate.
- Require fresh estimates after dependency rework, reject duplicate acceptance, and recover a readable historical scenario when the head checksum fails. The [observed-work guide](docs/observed-work.md) explains the transactional database upgrade.


## [2.0.0] - 2026-11-30

### Durable planning workspace

- Import reviewed routing plans and retain their source digest, snapshots and operator decisions in a local SQLite workspace.
- Forecast multi-wave effort against shared workers, role limits, temporary outages and assignment deadlines.
- Fork named scenarios at a historical revision and compare individual assignment schedules, dependencies and availability.
- Record accepted outputs, retract downstream acceptances, revise prerequisites and track owned exceptions through resolution.
- Restore an earlier snapshot, inspect decision history and reject stale concurrent edits. See the [migration guide](docs/planning-workspace.md#migration-and-verification).


### Added

- Inspect audit snapshots with `compare-audits`, group outstanding findings by
  owner and severity, and optionally require closure readiness with `audit --require-ready`.
  The remediation queue now includes accepted significant risks that prevent a pass.
- Explore the contract, inspection and packaging paths in the offline architecture map.

- The next release adds an optional evidence-date gate: `evidence --as-of DD-MM-YYYY --max-age-days N --require-current` rejects empty, stale, future or undated source sets while retaining the full inspection.

- `scripts/inspect_records.py connection MESSAGE... [--advertise TOKEN]...
  [--require-closed]` checks a recorded connect exchange, in delivery order,
  against the `connect.md` lifecycle: one version and correlation per
  connection, conflicting message ID reuse, one leading request, one response
  from the Orchestrator, the negotiated set on acceptance (and, with
  `--advertise`, the exact negotiation reply), nothing after a refusal,
  handoffs from the Orchestrator, statuses from handoff recipients, one final
  result, and the negotiated set in the result envelope. Identical
  redeliveries are skipped, and open handoffs, satisfied results with open
  gaps and gaps without a decision are reported as observations. The new
  `conformance/connection/` suite pins the rules, and `scripts/validate.py`
  runs it and requires the `connect.md` acceptance and refusal examples to be
  conforming connections. Each message of the 0.6.0 examples passed on its
  own while its result broke the negotiated-set rule.
- `scripts/install_skill.py --project DIR` installs the skill into
  `DIR/.agents/skills/agent-team-os` from the tool's own package root, never
  from an archive. It creates `.agents` and `.agents/skills` only when absent,
  refuses a parent that redirects outside the project, refuses an existing
  skill directory without touching it, creates each file exclusively, and on
  any failure removes only what that run created. `--compare` reads an
  installed skill and reports identical, changed, missing, extra and
  non-regular entries, exiting 0 only when they match. The manual recipes
  still work and are kept as the alternative; a failed manual copy could leave
  a partially populated directory.
- `scripts/inspect_records.py dispatch PLAN HANDOFF... [--accepted ID]...
  [--blocked ID]...` checks the handoffs actually sent against the approved
  routing plan. Each handoff binds to the assignment whose brief it carries
  exactly, ignoring only `role_brief_version`. A brief that matches no
  assignment fails and lists the differing field names, never their values;
  so do a brief that matches two assignments, one assignment handed to two
  recipients, and dispatch before the dependencies are accepted or while the
  assignment is blocked. A widened access scope used to pass every check.
- `scripts/author.py` composes every v0.2 connect message type. `request`
  writes offered and required capabilities; `response --request FILE
  --advertise TOKEN` writes the exact negotiation reply with reversed
  endpoints and the copied correlation; `status` requires a decision for a
  `gap`; and `result` records the negotiated set in the envelope
  `capabilities`, from an accepted response of the same connection and
  endpoints or from explicit `--capability` tokens. `handoff --evidence ID`
  writes `payload.evidence` and `brief --prohibit TEXT` writes
  `prohibited_actions`. Existing invocations write the same bytes as before.
- Failure output from `scripts/inspect_records.py`, `scripts/author.py` and
  `scripts/evaluate.py` names the rule that failed. Each tool keeps its exact
  generic `error` string and exit status, and adds `reason`, fixed tool text
  such as `unknown accepted assignment` or `date must use DD-MM-YYYY`. A record
  that does not conform also adds `failures`: up to 20 schema diagnostics in
  JSON-path form, with any field name the schema does not declare shown as
  `*`. Neither key ever echoes input values, argument text or file paths, and
  unreadable input keeps the generic error alone. The rules raise the new
  `RecordError` in `scripts/workflows.py`, a `ValueError` subclass.

### Fixed

- The shared JSON record reader checks for a regular file before opening the
  path and checks the opened file again before reading. On platforms with
  nonblocking open, a path that becomes a FIFO cannot stall the second check.
- Accept zero-padded four-digit years below 1000 in evidence freshness dates consistently across platforms; do not depend on platform-specific `strftime` year padding.
- Fix JSON numeric equality for exactly equal integer and floating-point values beyond 2^53, and accept arbitrary-precision integer schema bounds without float-conversion overflow.

- Package verification now hashes and checks one bounded ZIP snapshot. Replacing
  an archive during verification can no longer combine one file's digest with
  another file's contents, and a file that grows after opening still respects
  the 32 MiB archive limit.
- `connect.md` no longer tells a sender to record `negotiated_capabilities` in
  the final `result` message. The `result` payload rejects that field, so a
  sender following the rule built a message `scripts/check.py connect` refuses.
  The negotiated capability set now travels in the envelope `capabilities`
  field, the final `result` worked example carries it, and
  `scripts/validate.py` holds the connect.md field tables and rules to the
  shipped connect schemas.
- Package verification rejects an archive whose bytes hold anything besides the
  listed entries, or whose local headers disagree with the central directory.
  An extra local entry, such as a second `SKILL.md` placed before the central
  directory, used to pass verification while an extractor that streams local
  headers, such as `bsdtar` reading a pipe, unpacked it over the verified file.
  Data descriptors are rejected; the included builder never writes them, and
  Deflate archives from 0.5.0 and earlier still verify.
- Routing plan ownership checks treat canonically equivalent write resource
  names as one name. A name spelled with a precomposed `U+00E9` and the same
  name spelled with `e` and a combining `U+0301` render identically, but two
  assignments could each own one spelling and `scripts/check.py plan` reported
  no conflict.
  `inspect_records.py compare-plans` no longer reports such a respelling as a
  scope change.
- `connect.md` no longer says the `result` payload mirrors the shape of
  `evals/result.schema.json`. The two schemas share no field names.
- Printing `docs/architecture.html` now includes the component table. The print
  stylesheet hides the map and the page script collapses the table on load, so
  a printed page held neither.
- `examples/closure-walkthrough.py` refuses an existing output path with one
  fixed JSON error and exit code 1. It used to end in a Python traceback that
  printed the local path. An output path that is a dangling symlink, or that
  passes through one (`link/sub`, `link/../link`), is refused too, so the run
  cannot write through the link.
- `scripts/package.py` reports a damaged `VERSION` or `package-manifest.json`
  as one `package was not built` line on standard error and exits 1, before it
  creates the output directory. It used to end in a Python traceback. A missing
  input file, or a listed file that cannot be read, is named without its local
  path.
- `make` targets fall back to `python3` on hosts where no `python` command is
  installed. `make ci` used to stop with `python: No such file or directory`
  there. `make PYTHON=...` still overrides the choice.

## [0.6.0] - 2026-10-09

No schema or wire version changed. Connect v0.1 and v0.2, packet v0.1 and
v0.2, and every other contract keep their acceptance behavior. See
`docs/release-notes-0.6.0.md`.

### Added

- A reference capability negotiator: `negotiate()` in `scripts/workflows.py`,
  the `scripts/inspect_records.py negotiate REQUEST --advertise TOKEN`
  subcommand, and the `conformance/negotiation/` suite. `scripts/validate.py`
  runs the suite, checks the `connect.md` capability vocabulary against the
  reference baseline, and requires the specification's acceptance and refusal
  examples to be what the rules produce for its request example.
- `--version` on every command-line tool, printing `agent-team X.Y.Z`, and
  `scripts/version.py`, the single reader of `VERSION` for the tools, the
  Makefile and CI.
- Manifest completeness in `scripts/validate.py`: every file under the shipped
  trees and every root document must be listed in `package-manifest.json`, and
  the current release notes must exist, ship and carry the
  `# Agent Team X.Y.Z` title.
- `scripts/validate.py` checks every path `SKILL.md` cites and the skill
  metadata description, and reports malformed schema keyword values per
  location.
- A Dependabot configuration for the pinned GitHub Actions, a `make ci` target
  that runs every CI step in order, and `tests/test_ci_config.py`.
- A release gate and build provenance. `scripts/validate.py --release-tag TAG`
  requires the tag to be `v<VERSION>`, a dated changelog entry for that version,
  and shipped release notes. The release workflow runs it first, refuses a tag
  whose commit is not on `main`, and attests the archive with `actions/attest`,
  so `gh attestation verify` can authenticate releases from 0.6.0 on.

### Changed

- Package members are stored uncompressed (method 0) instead of Deflate, so the
  release digest reproduces from source on any supported Python, including
  CPython builds that ship zlib-ng. Archive bytes and the digest change, and
  the archive is about 400 KB instead of about 115 KB. The verifier still
  accepts Deflate archives from 0.5.0 and earlier.
- Audit author and auditor IDs, and paired-evaluation runner and reviewer IDs,
  are compared ignoring case, surrounding whitespace and Unicode compatibility
  forms. A record whose two IDs differ only in those ways now fails, and a
  blank runner or reviewer ID is rejected.
- The `connect.md` worked examples follow the negotiation rules. Example 2
  negotiates `["bounded-scope", "evidence-trace"]`, and example 3 is the rules'
  refusal of example 1 under its own `message_id` (`msg-0006`). The refusal
  separator is pinned to a comma and a space. Implementers who copied the old
  example text should update it. No schema or existing conformance case
  changed.
- `skill/agent-team-os/agents/openai.yaml` describes the contract layer instead
  of coordination. `SKILL.md` names `scripts/validate.py` as the conformance
  runner and says the paths it cites live in the source package.
- CI runs on pushes to `main`, pull requests and manual dispatch, cancels
  superseded pull request runs, stops after 15 minutes, and checks out without
  persisting credentials. `make package` runs the rubric cases first.
- The showcase, contributor guide, evaluation protocol, connect specification
  introduction and overview art no longer describe a delegation gate or a
  coordination workflow, and the README repository map lists every schema,
  template and tool.
- The 0.1.1 to 0.1.10 and 0.5.0 release notes and the showcase now ship in the
  package.

### Fixed

- `scripts/validate.py` no longer passes silently when an ancestor directory is
  named `dist` or `.git`, as in the README's `dist/expanded` extraction layout.
  It skips `.venv`, `node_modules` and similar directories inside the checkout,
  and reports an empty Markdown link target instead of crashing.
- A nullable `type` list, a string count or bound, or a string `required` in a
  schema now fails with a clean error instead of a `TypeError` or a silent
  misread, and an unusable schema is a failed check rather than a traceback.
- A schema `pattern` `$` anchors only at the end of the string, as in
  ECMA-262, so a trailing newline no longer matches.
- Packet record paths with a component that ends in a dot or a space are
  rejected, and a record that names a file another record already lists
  (including through a hard link) fails, so one file can no longer count as two
  records on Windows.
- Evaluation records inside a packet are checked against the caller's
  `schema_root` instead of the bundled run schema.

## [0.5.0] - 2026-10-04

- Separate the wire-format and tool pack from the coordination protocol. The
  shipped `SKILL.md` and `README.md` no longer assert a specific delegation
  gate, stop-condition rule, audit taxonomy, or finding classification. The
  coordination protocol is documented in the host runtime that consumes this
  skill; this package ships the contract layer and the tooling only.
- Drop the named-role table and the seven-step workflow diagram from `README.md`.
  The role-brief schema still accepts any non-empty role string, and the
  host runtime decides which role names are valid for a given task. The five
  role names that appeared in earlier versions remain as examples in
  `templates/role-brief.md`, `examples/routing-scenarios.md`, and the
  conformance cases; new templates and examples are not required to use them.
- Update the install snippet, the package archive name, the repository map,
  and the release notes to reflect version `0.5.0`. No schema version bumped.
- Run the rubric case suite in the release workflow before the package is built.
  CI already did; a tag could still publish when the cases had drifted.
- Reject a v0.2 refusal whose reason or next step is only whitespace. `minLength`
  counted those strings as nonempty, and the v0.1 contract is unchanged.
- Reject duplicate object keys in repository JSON read by the contract checker.
  The last value used to win, so a repeated schema field could hide the first one.
- Reject a rubric task ID that is only whitespace. A space was truthy, so the
  runner treated it as a real id and reported a case-set mismatch instead.
- Reject duplicate JSON object keys in the rubric and in rubric case files.
  `json.load` kept the last value, so an earlier conflicting field was ignored.
- Check a connect conformance case's declared `violation` against the diagnostics
  the checker actually produced. The v0.2 wrong-version case had named the v0.1
  contract.
- Apply the full result schema when checking `evals/results.v0.1.json`, so an
  extra field or a short `arms` list is rejected instead of reported as conforming.
- Reject a nested schema `$id` that reuses another contract's identity. The
  routing plan's embedded brief no longer claims the role-brief schema URI.
- Treat numerically equal JSON numbers as equal for `const`, `enum`, and
  `uniqueItems`, so `1` and `1.0` are one value while `true` stays distinct.
- Refuse a document that exceeds the contract depth limit inside an `if`
  condition, instead of treating that limit as a failed condition and accepting
  the document through `else`.
- Verify the release archive against the reviewed source before publishing it,
  not only against the checksum written by the same build.
- Declare a unique `$id` on every shipped schema, and check that each one is
  present and unreused.
- Refuse an unreadable or ambiguous `evals/tasks.json` with a one-line reason
  and exit status 2 instead of a traceback, reject a duplicate rubric task ID,
  and cover the runner with unit tests.
- Cover the assertion keywords the shipped schemas rely on and the contract
  checking guide claims: length and size bounds, inclusive numeric limits,
  unique items, `allOf`, the `else` branch and the nesting depth guard.
- Check the documented package archive name in every shipped document, not only
  in the README, so a version bump cannot leave stale commands in the
  verification and walkthrough guides.
- Report a shipped schema keyword the bundled validator cannot enforce, and a
  local schema reference that does not resolve, before any document is checked.
- Check the version table in `schemas/VERSIONS.md` against the shipped schemas,
  so a schema version bump cannot leave the pinned table silently wrong.
- Report a connect conformance case whose `expect` is neither `valid` nor
  `invalid`, instead of reading any other value as `invalid` and reporting a
  match for the opposite of what the case declares.
- Stop the `validate` Makefile target from running the contract check twice and
  printing a duplicate report.
- Ship `evals/runner.py` and the `evals/cases/` fixtures in the package manifest,
  so the released evaluation suite includes the check that keeps it honest.
- Run the bounded rubric case suite in CI, so drift between `evals/tasks.json`
  and the shipped `evals/cases/` fixtures fails the build.
- Derive the CI package verification path from `VERSION` instead of repeating the
  current version, so a version bump cannot leave CI verifying a missing archive.
- Add opt-in v0.2 packet closure linking required evidence claims and audit
  results to an expected output revision, with exact-byte receipt verification.
- Include a fully synthetic operator walkthrough and extracted-package regressions
  for incomplete, altered, stale, and replayed records; preserve v0.1 behavior.

## [0.4.0] - 2026-09-11

- Trace blocked work, invalidate dependent acceptance and group readiness by budget.
- Identify downstream rework after plan changes and claim rechecks after evidence changes.
- Review evidence age with an explicit date and route audit queues to owners.
- Copy exact plan briefs and compare handoff/response envelopes while keeping
  recorded response acceptance separate from unverified handoff binding.
- Diagnose per-record packet drift while preserving exact-byte receipt checks.

## [0.3.0] - 2026-09-10

- Author complete briefs and explicit v0.2 handoffs or actionable refusals.
- Inspect dependency readiness, plan changes, evidence impact and audit remediation.
- Export per-task paired evaluation evidence and escaped Markdown reports.
- Check bounded local record packets and preserve exact-byte receipts for drift checks.
- Preserve v0.1 wire compatibility and existing independent evaluation boundaries.

## [0.2.0] - 2026-09-09

- Add local JSON contract checking for authored briefs, messages, routing plans,
  evidence ledgers and audit closure records.
- Enforce the complete shipped connection schema, including nested payloads.
- Add revision-aware handoff, resumption and bounded execution workflows.
- Summarize complete paired evaluation records without performance claims.
- Verify package content against reviewed source before extraction.
- Include operator guidance and checked examples in deterministic packages.

## [0.1.10] - 2026-09-04

- Added a deterministic **capability negotiation** algorithm to `connect.md`
  (the `## Capability negotiation` section): the exact accept/refuse rules, the
  `missing` and `negotiated` set computations, and the edge cases (offered vs
  required, unknown capabilities, reproducible ordering, and required refusal
  reasons).
- Added a versioned **connect conformance suite** at `conformance/connect/`
  (`cases.json` plus a README), in the spirit of `evals/`: named connect messages
  with an expected `valid` or `invalid` outcome.
- Added `check_connect_conformance` to `scripts/validate.py`, which runs the suite
  in CI and asserts each case's actual conformance matches its expectation.
- Refactored the connect checks around a reusable `connect_violations` helper so
  the `connect.md` worked examples and the conformance suite share one code path.
- Packaged the new suite and added unit tests for `connect_violations` and the
  conformance outcome check.

## [0.1.9] - 2026-09-04

- Added `check_connect_examples` to `scripts/validate.py`. The worked examples in
  `connect.md` are now extracted from their fenced json blocks and verified as
  valid, conforming connect messages: the envelope is required, `connect_version`
  matches the schema const, the `type` is a known message type, each payload has
  its schema-required keys, and a handoff's `role_brief` has the six fields. The
  constraints are read from `schemas/connect.schema.json`, so the check stays in
  sync with the contract. The spec's examples are now machine-verified in CI
  instead of being only illustrative.
- Added a unit test covering a conforming example and one with a missing
  payload field.

## [0.1.8] - 2026-09-04

- Added `connect.md`, a versioned agent-interoperability specification for how an
  external agent or system connects to an `agent-team-os` Orchestrator. It defines
  the message envelope, capability discovery and negotiation, the message types
  (request, response, handoff, status, result), status and gap semantics, the
  security boundaries, versioning rules, and structured rejection behavior, with
  worked examples. It is a specification and protocol, not a runtime.
- Added `schemas/connect.schema.json`, the machine-readable connect message
  contract. The `handoff` payload reuses the six-field role brief.
- Added `check_connect` to `scripts/validate.py` to verify the connect schema
  requires the message envelope, declares all message types, and reuses the
  six-field role brief in a handoff. Added a unit test.
- Packaged both files and documented the spec in the README.

## [0.1.7] - 2026-09-04

- Hardened the link checker's destination parser in `scripts/validate.py`. The
  `LINK` regex previously captured a link destination up to the first `)`, so a
  destination containing a parenthesis was misparsed. It now handles one level of
  balanced parentheses. No existing repository link uses a parenthesis, so this is
  a strict robustness improvement, and it keeps the link-escape checks operating
  on the correct target.
- Added a unit test for a link whose destination contains a parenthesis.

## [0.1.6] - 2026-09-04

- Added `check_result_conformance` to `scripts/validate.py`. The repository ships
  `evals/result.schema.json` as the versioned result shape, but nothing previously
  verified that `evals/results.v0.1.json` actually conforms to it. The check now
  applies the schema's `const`, `enum`, and `required` constraints (top-level and
  per arm) using only the standard library.
- Added a unit test covering a conforming fixture and one that violates the
  const, enum, per-arm required, and top-level required constraints.

## [0.1.5] - 2026-09-04

- Added a `.gitattributes` that forces LF line endings (`eol=lf`) for all text
  files and marks binary assets as binary. `scripts/package.py` packages the
  working-tree bytes, so on a machine whose Git converts to CRLF the archive
  (and its SHA-256) differed from the Linux CI build, which would make the
  README's "verify the checksum" step spuriously fail. Normalizing to LF makes
  the packaged artifact byte-for-byte identical on every platform.

## [0.1.4] - 2026-09-04

- Corrected a stale reference in the README repository map: it still listed
  `release-notes-v0.1.0.md`, which the release-notes naming unification had
  already renamed to `release-notes-0.1.0.md`. The map now lists a real file and
  notes that release notes are versioned, one per release.
- Added `check_release_notes_references` to `scripts/validate.py`: any concrete
  `release-notes-*.md` filename referenced in a markdown file must exist under
  `docs/`. The repository map is a code block, not a link, so the link checker
  would not have caught this kind of drift.
- Added a unit test for a valid and a stale release-notes reference.

## [0.1.3] - 2026-09-04

- Added a `check_changelog_version` contract check in `scripts/validate.py`
  that confirms the newest `## X.Y.Z` entry in `CHANGELOG.md` matches `VERSION`.
  The README was already checked for version consistency; the changelog was not,
  even though the release process depends on it.
- Added a unit test covering a matching top entry, a stale top entry, and a
  changelog with no version entry.

## [0.1.2] - 2026-09-04

- Made the test suite portable to Windows: the symlink-dependent checks now
  probe for symlink support and skip gracefully when the platform (or the
  un-elevated test user) cannot create symlinks, instead of erroring. The
  platform-independent assertions in those tests still run.
- Tightened the `check_fields` contract check in `scripts/validate.py` to
  recognize each of the six field names only as a label (a markdown heading,
  a `Field:` line, or a table cell) rather than as a bare word, so a prose
  mention no longer satisfies the presence check.

## [0.1.1] - 2026-08-29

- Corrected the `$id` host in both schemas from the stale `oonyl.github.io` to
  `EauDoon.github.io`.
- Hardened `scripts/validate.py`: the link checker now rejects links that escape
  the repository root, and a new manifest check confirms every
  `package-manifest.json` entry resolves to a file inside the repository.
- Switched `.github/workflows/ci.yml` to `python3` for deterministic runs on the
  hosted runner.
- Added `.github/workflows/release.yml`, which builds the installable package and
  publishes a GitHub Release with the ZIP and SHA-256 checksum on a `v*` tag.

## [0.1.0] - 2026-08-03

- Corrected the role brief contract to six fields.
- Added reusable role brief and audit report templates.
- Added a machine-readable role brief schema and dependency-light validator.
- Added bounded evaluation fixtures with a strong solo baseline and an empty,
  versioned result record.
- Added deterministic packaging and checksum generation.
- Added CI and PowerShell or Bash installation guidance.

[Unreleased]: https://github.com/EauDoon/agent-team-os/compare/v2.10.0...HEAD
[2.10.0]: https://github.com/EauDoon/agent-team-os/releases/tag/v2.10.0
[0.6.0]: https://github.com/EauDoon/agent-team-os/releases/tag/v0.6.0
[0.5.0]: https://github.com/EauDoon/agent-team-os/releases/tag/v0.5.0
[0.1.1]: https://github.com/EauDoon/agent-team-os/releases/tag/v0.1.1
