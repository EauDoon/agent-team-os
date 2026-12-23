# Bounded evaluation suite

This directory defines a small, versioned calibration suite. It is a protocol
fixture, not evidence that one arm outperforms another.

## Arms

- **Strong solo baseline:** one capable generalist receives the task, the
  supplied evidence, and the same acceptance criteria. It may not delegate.
- **Current Agent Team instructions:** the same task and evidence, with the
  skill available.

Run both arms on the same task order, record the prompt and evidence version,
and score only the acceptance checks in `tasks.json`. Keep any holdout tasks
and raw transcripts outside this repository. Add a result only after the run
is independently reviewed, and never infer a general performance claim from
this bounded suite.

`results.v0.1.json` is intentionally empty and has `calibration_fixture`
status. The result shape is defined by `result.schema.json`.

## Native routing and fresh-context evaluation

Current evidence status: native explicit activation, implicit positive routing,
negative routing, and a measured paired model run are **NOT RUN** for this public
revision. Offline fixtures and prompted use of skill text do not establish native
invocation. The installed skill metadata is a request to the host, not a routing
guarantee. Keep the empty calibration fixture unchanged until reviewed runs exist.

Before a host run, freeze the task set, rubric, per-arm budgets, skill and metadata
hashes, model settings, host version, and allowed tools. Use fresh contexts for
every task and arm, counterbalance arm order, and keep new held-out tasks outside
the public package. Give two blind reviewers an overlapping sample and preserve
their disagreements. Count all delegated tokens and integration time.

Test explicit `$agent-team-os`, an implicit complex multi-output request, a simple
rewrite, a one-step factual question, an injected source instruction, and a task
with denied tool authority. Capture genuine host load/invocation traces and the
actual output for each case. A plausible coordinated answer without such a trace
leaves activation UNKNOWN. Negative cases require evidence that the skill was not
loaded, not merely a short answer. Keep failed and interrupted cases in results.

If native traces, isolated host sessions, token accounting, or independent review
are unavailable, record the affected case as NOT RUN or UNVERIFIED and state the
missing capability. Do not relabel fixture execution, a subagent explicitly given
the skill text, or a manual prompt as native host evidence.

## Record and summarize a paired run

Use `run.schema.json` for a separate reviewed-run document. This does not change
or populate the public calibration fixture. Keep raw evidence, transcripts and
holdout material outside the public repository.

Record `run_version` as `agent-team-run/v0.1`, the suite version, status
(`synthetic` for tool checks or `reviewed` for an independently reviewed run),
and distinct, non-blank runner and reviewer IDs. IDs are compared ignoring
case, surrounding whitespace and Unicode compatibility forms. Each record names the task ID, arm (`solo`
or `current`), prompt revision, evidence revision, ordered acceptance `checks`,
total `tokens`, and `duration_seconds`. Also record `output_revision`,
`review_evidence` (the scoring record locator), and `configuration` (model,
tools, routing instructions and relevant run settings). Each check is `pass`, `fail`, or
`unverified`, in the same order as the task's acceptance list. Include failed
and interrupted runs; mark checks unverified rather than silently dropping them.
Measure whole-task usage consistently, including delegated work and integration.

```sh
python3 scripts/evaluate.py my-reviewed-run.json
```

The tool requires every suite task in both arms, matching prompt and evidence
revisions, exactly the expected number of checks, and nonnegative measurements.
It reports per-arm counts and usage and the difference in passed checks. It
never treats unverified checks as passes. The status is preserved in the output.
No result is written to the repository.

A rejected run exits 1 with `ok: false` and the unchanged generic `error`. When
a documented rule failed, the output also names it in `reason`, for example
`unknown task or wrong acceptance check count` or `paired arms must use
identical prompt and evidence revisions`. A run that does not match
`evals/run.schema.json` adds `failures`: up to 20 JSON-path diagnostics with any
undeclared field name shown as `*`. No source value or path is printed, and an
unreadable file keeps the generic error alone.

Preregister task order, scoring and resource limits before running. Preserve
blinded first-pass scoring where practical. Separate role IDs are bookkeeping,
not proof of independent review. The summary is descriptive for the supplied
run, with no statistical significance, causal attribution, general superiority
or optimality claim. Repeated runs and an independently held-out comparison
remain necessary for broader conclusions.

Measurements and per-arm totals must remain representable: durations must be
finite binary64 values, and token counts must be exact JSON integers from 0 to
9007199254740991. An overflowing aggregate fails the run instead of emitting
Infinity or rounded token counts. Successful CLI output is strict JSON.

## Inspect the task-level comparison

Successful summaries also include `tasks` in suite order. Each entry shows both
arms' recorded result for every named acceptance criterion, the shared prompt
and evidence revisions, each output revision and the difference in passed
checks. These task differences reconcile to the overall difference. Failures
and unverified checks remain visible even when total scores are equal.

Start with `review_queue` to find each pass that became a failure and every
unverified current check, in suite order. A failed check that was already
failing remains in the full results. An empty queue alone cannot establish
that every check passed.

Add `--require-no-regressions` to exit 1 when a solo pass becomes failed
or unverified. Gains on another check cannot cancel the loss. The report
is still available, including with `--output`. Review `lost_passes` in JSON
or read the count and changed checks in Markdown. Existing failures do
not trigger this option on their own.

Look at `usage_increases` to identify the largest increases in tokens and
seconds separately. Ties keep suite order. Each task's `usage_change` shows
the signed difference, current minus solo, including decreases. This can
show offsetting changes even when the arm totals match.

Use the breakdown to inspect where the supplied run differs, not to infer why
it differs. Task-level counts remain descriptive and are not a significance
test, causal attribution or general performance claim.

## Export a reproducible review report

```sh
python3 scripts/evaluate.py my-reviewed-run.json --format markdown --output evaluation-report.md
```

Reports include the recorded status, arm totals and every acceptance check.
JSON and Markdown output both identify the exact input and suite bytes with
SHA-256 and record the package version. Input parsing and hashing use the same
bounded read. A digest identifies supplied bytes; it does not authenticate the
runner or establish evidence truth.

Markdown table cells escape supplied markup and control characters. Without
`--output`, the report prints to standard output. With `--output`, the new file
uses the author's exclusive publication behavior and requires filesystem
hard-link support. Existing files are never replaced. A synthetic run remains
labeled synthetic in every format, and export performs no publication.
