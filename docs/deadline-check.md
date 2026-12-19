# Can we meet the deadlines with the current staff?

`deadline-check` checks whether all outstanding output deadlines in a saved scenario can be met together. A late forecast from `show` describes one scheduling policy. Before changing staffing, look for a different schedule with the same capacity. A feasible result supplies the occupied worker-waves so an operator can verify it.

## Reproduce a miss that staffing does not need to fix

From a reviewed checkout or extracted package, start a new local database. The routing template has separate requirements, build and review assignments. Give the reviewer the requirements as its sole prerequisite and give the independent build two waves of effort.

```sh
python3 scripts/planner.py choice.sqlite init templates/routing-plan.json --actor lead --reason "Start deadline study"
python3 scripts/planner.py choice.sqlite workers 1 --expect 1 --actor lead --reason "One worker available"
python3 scripts/planner.py choice.sqlite depend build --expect 2 --actor lead --reason "Build can proceed independently"
python3 scripts/planner.py choice.sqlite depend review --on requirements --expect 3 --actor lead --reason "Review the requirements"
python3 scripts/planner.py choice.sqlite effort build 2 --expect 4 --actor lead --reason "Build needs two worker-waves"
python3 scripts/planner.py choice.sqlite deadline build 4 --expect 5 --actor lead --reason "Build due wave four"
python3 scripts/planner.py choice.sqlite deadline review 2 --expect 6 --actor lead --reason "Review due wave two"
python3 scripts/planner.py choice.sqlite show --revision 7
python3 scripts/planner.py choice.sqlite deadline-check --revision 7
```

The ordinary forecast schedules build in waves 1–2, requirements in wave 3 and review in wave 4. Enumerating the four occupied slots gives exactly one schedule that meets both deadlines.

| Wave | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| Existing forecast | build | build | requirements | review |
| Feasible witness | requirements | review | build | build |

The review needs the requirements in an earlier wave. With a wave-2 deadline and one worker, these two tasks must occupy waves 1 and 2 in that order. The two build waves therefore fit exactly in waves 3 and 4. The check reports `feasible` with method `enumerated_witness` and leaves the saved scenario unchanged.

## Find the fewest workers for all outstanding deadlines

Run `python3 scripts/planner.py choice.sqlite deadline-staffing --revision 7`.
The example above needs just one worker even though the ordinary forecast
misses a deadline. Inspect the final trial's witness before relying on
the result. The command does not change staffing or schedule any work.

The study tests total worker counts starting at one. The limit is the smaller
of the routing budget's parallel cap (64 without a budget) and the task count.
Role caps, outages and dates stay fixed. Each trial uses the same feasibility
checks and limits as `deadline-check`. A `minimum_found` result includes
`minimum_workers` and the proof for every smaller count. An unresolved
count stops the study with `unknown`, even if more workers might suffice.
With no outstanding dates there is no minimum to report. Historical deadlines
remain separate. Undated tasks outside the required prerequisites may wait.

## Test one staffing intervention

Use `--role-slot ROLE` to relax that role's effective concurrent-worker cap by one, up to the available total workers. The total worker count, all other role caps, outages, deadlines, estimates, dependencies and observation cutoff stay fixed. This models a qualified slot becoming available within an existing roster. The operator must establish whether such coverage exists in practice.

```sh
python3 scripts/planner.py choice.sqlite fork serial --revision 7 --actor lead --reason "Examine delay in prerequisite"
python3 scripts/planner.py choice.sqlite --scenario serial workers 2 --expect 1 --actor lead --reason "Two workers available"
python3 scripts/planner.py choice.sqlite --scenario serial staff Maker 1 --expect 2 --actor lead --reason "One Maker slot"
python3 scripts/planner.py choice.sqlite --scenario serial effort requirements 2 --expect 3 --actor lead --reason "Second requirements wave"
python3 scripts/planner.py choice.sqlite --scenario serial deadline-check --revision 4 --role-slot Maker
```

The two-wave requirements task followed by one review wave cannot finish before wave 3. The review is due at wave 2. Raising Maker capacity from one to two changes no date in that dependency bound. Both sides return `infeasible`.

A role cap can be decisive. Consider two independent two-wave Maker outputs feeding a one-wave review due at wave 3, with two total workers. One Maker slot supplies at most three worker-waves by the deadline while the outputs alone require four. Two Maker slots allow both outputs in waves 1–2 and the review in wave 3. If the Maker role is unavailable in wave 2, both outputs cannot be complete before wave 3 and the review again misses. These three cases run against fresh SQLite workspaces in the release regression suite.

## Interpret the evidence

| Result | Evidence to inspect |
| --- | --- |
| `feasible` | `witness.segments` covers each required task. `witness.due_finishes` gives an inclusive finish for every outstanding deadline. The checker validates effort, ordering, staffing, role availability and due dates. |
| `infeasible` | A dependency-length lower bound, a total or role capacity deficit by a deadline, or an exhausted finite search rules out a schedule under the recorded assumptions. |
| `unknown` | An exception, stale estimate, pending acceptance, or search limit prevents a conclusion. Resolve the named gate or revise the inputs using the normal operator workflow. |
| `no_outstanding_deadlines` | The scenario has no uncompleted work with a due wave. Already accepted or observed-complete outputs appear separately under `historical_deadlines`, with their available timing evidence. |

`reference_deadlines` reports the ordinary forecast for each capacity setting. If the relaxed cap changes that policy's order and it now misses a deadline, the checker can reuse a checked baseline schedule under the more permissive cap. A later policy forecast alone cannot overturn a feasible witness. A role already at the total worker ceiling produces `no_effective_capacity_change`.

The scope includes every outstanding due task and all its unaccepted prerequisites. Other undated work can be postponed. Each task uses one worker of its recorded role, can pause between waves, and resumes with its remaining effort. A dependent can first work in the wave after a prerequisite finishes. Future handoffs carry the ordinary forecast's immediate-acceptance assumption. Already completed prerequisites awaiting an actual operator decision make the result unknown. Historical lateness stays separate from the prospective decision. A witness describes a model schedule and grants no dispatch authority.

## Method and limits

First, the checker validates any witness already present in the ordinary forecast. It then tests necessary bounds. For each due prefix it includes the prerequisite closure exactly once, counts required worker-waves globally and by role, and subtracts inclusive blackout waves from each role's available capacity. It also checks earliest dependency-chain finishes with unlimited staffing. A failed necessary bound is sufficient to prove infeasibility.

When the bounds pass and the forecast misses, the checker enumerates legal worker subsets one wave at a time, including idle choices. States with the same remaining work vector at the same wave have the same future options. A state is discarded when outstanding effort for a due task exceeds even one worker's remaining waves before its deadline. A completed path yields a schedule that passes a separate witness checker. If all paths are eliminated, the finite model is infeasible. Exact search admits up to 10 required tasks, 32 future waves and 60,000 attempted transitions per capacity setting. A useful existing witness or necessary bound can still settle a larger model. Exhausting the search budget is reported as unknown.

The modeling references are MiniZinc's cumulative resource constraint and OR-Tools' definitions of feasible, infeasible and unknown. This implementation uses Python's standard library. The test oracle takes a different route: it assigns combinations of calendar slots to each task and checks overlaps and predecessor finishes directly. Run `python3 -m unittest discover -s tests -p test_deadline_check.py -v` in a source checkout. [MiniZinc scheduling constraints](https://docs.minizinc.dev/en/stable/lib-globals-scheduling.html#cumulative) · [OR-Tools solution statuses](https://developers.google.com/optimization/cp/cp_solver)

Existing format-1 and format-2 workspaces require no migration for this read-only command. Use `--revision N` to reproduce a decision from the same saved inputs after the scenario changes.

If the decision is to postpone one target while keeping every other due date fixed, run the [deadline extension study](deadline-extension.md) on the same saved revision.
