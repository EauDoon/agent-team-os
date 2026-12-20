# How far must one deadline move?

When `deadline-check` proves a portfolio of outstanding deadlines infeasible, an operator may be able to move just one. Use `deadline-extension TASK --latest WAVE` to find the smallest supported postponement inside an inclusive window. It protects every other outstanding due wave, keeps the recorded calendar and staffing fixed, and reads a single saved scenario revision.

## When no single date change is enough

Use `deadline-relief --protect review` to find the fewest due dates to renegotiate. It tries every tied choice at the first feasible size. Protect more dates if needed to leave at most five negotiable dates. Suspending a date keeps its work in the plan, including any prerequisite still needed for a retained deadline. A choice with no dates left has no deadline witness.

Use `deadline-shift --protect review --max-waves 4` for a uniform postponement of the other outstanding dates. The study starts at zero and checks each whole wave up to the requested limit (1–12). If a smaller trial is unresolved, the command returns unknown. The relief study also marks an incomplete tie list with `options_complete=false`.

Both commands accept repeated `--protect ID` and an optional saved `--revision`. Neither edits the scenario. With one worker, unit efforts, approval, build and criteria due at wave 1 and review due at 3 after criteria, three pairs tie for minimum relief. A common shift needs three waves to keep review fixed. Two waves suffice if review moves too.

## Reproduce the decision

From a checkout or extracted package, use a new local database. The [synthetic input plan](../examples/deadline-extension-plan.json) has one worker and four tasks. Approval is due at wave 1, the two-wave build is due at wave 6, and review is due at wave 2. Review depends on one wave of criteria work.

```sh
python3 scripts/planner.py dates.sqlite init examples/deadline-extension-plan.json --actor lead --reason "Start synthetic review"
python3 scripts/planner.py dates.sqlite effort build 2 --expect 1 --actor lead --reason "Two build waves"
python3 scripts/planner.py dates.sqlite deadline approval 1 --expect 2 --actor lead --reason "Fixed approval date"
python3 scripts/planner.py dates.sqlite deadline build 6 --expect 3 --actor lead --reason "Fixed build date"
python3 scripts/planner.py dates.sqlite deadline review 2 --expect 4 --actor lead --reason "Requested review date"
python3 scripts/planner.py dates.sqlite deadline-check --revision 5
python3 scripts/planner.py dates.sqlite deadline-extension review --latest 6 --revision 5
```

The current forecast places review at wave 5. The joint feasibility check proves that approval, criteria and review need three worker-waves by wave 2, while the worker can supply two. The extension study returns `minimum_extension`, a checked review due wave of 3, and one additional wave.

| Wave | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| Original forecast | approval | build | build | criteria | review |
| Checked schedule | approval | criteria | review | build | build |

The approval occupies wave 1. The earliest remaining wave for criteria is 2, and review first fits in wave 3. Build finishes by its original wave-6 commitment. An independent enumeration of task-to-wave placements verifies this minimum without using the planner's scheduling policy.

## Review a proposal, then restore

The study changes no deadlines. To rehearse the result, fork the checked revision and record the chosen due wave explicitly.

```sh
python3 scripts/planner.py dates.sqlite fork proposal --revision 5 --actor lead --reason "Review the checked date locally"
python3 scripts/planner.py dates.sqlite --scenario proposal deadline review 3 --expect 1 --actor lead --reason "Test minimum extension"
python3 scripts/planner.py dates.sqlite --scenario proposal deadline-check --revision 2
python3 scripts/planner.py dates.sqlite --scenario proposal restore 1 --expect 2 --actor lead --reason "Close rehearsal"
```

The fork passes its joint deadline check at revision 2. Restoring revision 1 creates a new revision on the fork. Baseline revision 5 remains available throughout. An expected-revision mismatch rejects a stale edit.

For a disconfirming case, make approval require two worker-waves by wave 1. Even an arbitrarily late review cannot repair the protected approval commitment.

```sh
python3 scripts/planner.py dates.sqlite effort approval 2 --expect 5 --actor lead --reason "Approval now needs two waves"
python3 scripts/planner.py dates.sqlite deadline-extension review --latest 100 --revision 6
python3 scripts/planner.py dates.sqlite deadline-extension review --latest 6 --revision 5
```

The first study reports `protected_deadlines_infeasible` and identifies approval in its proof. Replaying revision 5 returns the original one-wave postponement.

## Read the bounds

| Status | Meaning |
| --- | --- |
| `original_date_feasible` | A checked schedule meets the original deadline and its peers. The extra waves are zero. |
| `minimum_extension` | The offer meets all original obligations at the revised target date. Every smaller permitted date has been ruled out. |
| `feasible_upper_bound` | `checked_offer` is a valid planning option. A smaller extension may also work. Inspect `earliest_not_ruled_out` before interpreting the interval. |
| `no_feasible_date_in_window` | Every permitted target date through `latest_allowed_wave` is infeasible. A date beyond the supplied window is outside this conclusion. |
| `protected_deadlines_infeasible` | The fixed peer deadlines remain infeasible after removing the target's due constraint entirely. If a peer depends on the target, the target work still has to happen. |
| `unknown` | No checked offer is available in the window. Inspect operator gates, search limits, and any dates already rejected. |

`checked_offer.witness` gives the worker-wave intervals and every protected finish. `ruled_out` carries the highest proved rejected date and the capacity, dependency or exhaustive-search evidence supporting it. A target-specific dependency bound can rule out an entire prefix from a single date check. `date_checks` lists the dates actually probed. Unknown probes are preserved.

## Method and limits

Moving one deadline later only relaxes a constraint. A schedule that meets an earlier date still meets every later one with the same peers. Conversely, a proof that a date is impossible also rules out every earlier date. The study keeps these two kinds of evidence separately. It rechecks existing schedules against the full original set of required assignments, including a schedule from the protected-peer study when it covers the target. This matters when changing a deadline changes greedy ordering. A later policy forecast cannot erase an already valid schedule.

The study probes up to 12 candidate target dates, plus one separate peer-only check where applicable. Its schedule checks use the [bounded deadline method](deadline-check.md). When a probe is inconclusive, the study tries other untested dates within the remaining interval. At the limit it returns any checked upper bound and the best surviving lower bound. For example, wave 6 can be feasible while the smallest defensible statement is that the minimum lies between waves 3 and 6. A checked offer alone cannot establish that all earlier dates fail.

The selected task must have an outstanding recorded deadline. Historical or accepted outputs retain their timing evidence. Unresolved acceptance, exceptions and stale estimates remain operator decisions. Work uses the same observed cutoff, assignment effort, role limits, outages, future handoff assumptions and precedence model as `deadline-check`. Undated work outside the required prerequisite closure can be deferred. No worker assignment, external communication, or deadline change is carried out by the study. Existing format-1 and format-2 workspaces can be read without migration.
