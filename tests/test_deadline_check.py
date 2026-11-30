"""Deadline decisions through a fresh workspace and an independent slot-placement oracle."""

import copy
import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from scripts.deadline_check import deadline_check
from scripts.planning_model import initial_state


ROOT = Path(__file__).resolve().parents[1]


def routing_plan(tasks):
    template = json.loads((ROOT / 'templates/routing-plan.json').read_text(encoding='utf-8'))
    first = template['assignments'][0]
    result = {k: v for k, v in template.items() if k not in ('assignments', 'budget')}
    result['assignments'] = []
    for key, role, parents in tasks:
        task = copy.deepcopy(first)
        task.update(id=key, output='out-' + key, depends_on=parents)
        task['brief']['role'] = role
        result['assignments'].append(task)
    return result


def placement_oracle(tasks, work, due, workers, caps, outages, cutoff=0):
    """Place each task's occupied waves, never selecting ready subsets or calling the planner."""
    horizon = max(due.values())
    placed, counts, role_counts = {}, {}, {}
    def assign(index):
        if index == len(tasks):
            return {key: tuple(waves) for key, waves in placed.items()}
        key, role, parents = tasks[index]  # fixtures supply topological order
        first = max((placed[parent][-1] for parent in parents), default=cutoff) + 1
        free = [wave for wave in range(first, due.get(key, horizon) + 1)
                if counts.get(wave, 0) < workers and role_counts.get((role, wave), 0) < caps.get(role, workers)
                and not any(a <= wave <= b for a, b in outages.get(role, []))]
        for choice in itertools.combinations(free, work[key]):
            placed[key] = choice
            for wave in choice:
                counts[wave] = counts.get(wave, 0) + 1
                role_counts[role, wave] = role_counts.get((role, wave), 0) + 1
            solution = assign(index + 1)
            if solution is not None:
                return solution
            for wave in choice:
                counts[wave] -= 1
                role_counts[role, wave] -= 1
            del placed[key]
        return None
    return assign(0)


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / 'planning.sqlite'
        self.actor = ('--actor', 'planner', '--reason', 'synthetic deadline study')
        self.rev = 1

    def call(self, *args, ok=True):
        p = subprocess.run([sys.executable, str(ROOT / 'scripts/planner.py'), str(self.db), *map(str, args)],
                           cwd=self.root, text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0 if ok else 1, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def start(self, tasks, budget=None):
        plan = routing_plan(tasks)
        if budget is not None:
            plan['budget'] = budget
        path = self.root / 'routing.json'
        path.write_text(json.dumps(plan), encoding='utf-8')
        self.call('init', path, *self.actor)

    def edit(self, *args):
        self.call(*args, '--expect', self.rev, *self.actor)
        self.rev += 1

    def test_uniquely_feasible_resequence_refutes_greedy_miss_without_database_write(self):
        tasks = [('P', 'Maker', []), ('C', 'Maker', ['P']), ('B', 'Maker', [])]
        budget = json.loads((ROOT / 'templates/routing-plan.json').read_text())['budget']
        budget['max_parallel'] = 1.0
        self.start(tasks, budget)
        self.edit('effort', 'B', 2)
        self.edit('deadline', 'B', 4)
        self.edit('deadline', 'C', 2)
        expected = placement_oracle(tasks, {'P': 1, 'C': 1, 'B': 2}, {'B': 4, 'C': 2}, 1, {}, {})
        self.assertEqual(expected, {'P': (1,), 'C': (2,), 'B': (3, 4)})
        original = self.db.read_bytes()
        result = self.call('deadline-check', '--role-slot', 'Maker')
        base = result['baseline']
        self.assertEqual(base['reference_deadlines']['C']['forecast_finish'], 4)
        self.assertEqual(base['method'], 'enumerated_witness')
        self.assertEqual(base['witness']['segments'], {'P': [[1, 1]], 'C': [[2, 2]], 'B': [[3, 4]]})
        self.assertEqual(result['intervention']['effect'], 'no_effective_capacity_change')
        self.call('deadline-check', '--role-slot', 'unknown', ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_role_bottleneck_recovery_then_blackout_disconfirms_same_intervention(self):
        tasks = [('L', 'Maker', []), ('R', 'Maker', []), ('review', 'Review', ['L', 'R'])]
        self.start(tasks)
        for command in [('workers', 2), ('staff', 'Maker', 1), ('effort', 'L', 2),
                        ('effort', 'R', 2), ('deadline', 'review', 3)]:
            self.edit(*command)
        result = self.call('deadline-check', '--role-slot', 'Maker')
        self.assertEqual(result['baseline']['certificate']['kind'], 'role_capacity')
        self.assertEqual(result['intervention']['effect'], 'one_role_slot_restores_feasibility')
        self.assertEqual(result['intervention']['result']['witness']['due_finishes'], {'review': 3})
        previous = self.rev
        self.edit('outage', 'Maker', 2, 2)
        result = self.call('deadline-check', '--role-slot', 'Maker')
        self.assertEqual(result['intervention']['effect'], 'one_role_slot_insufficient')
        self.assertEqual(result['intervention']['result']['certificate']['kind'], 'exhausted_frontier')
        work = {'L': 2, 'R': 2, 'review': 1}
        self.assertIsNone(placement_oracle(tasks, work, {'review': 3}, 2, {'Maker': 2}, {'Maker': [(2, 2)]}))
        self.assertEqual(self.call('deadline-check', '--revision', previous, '--role-slot', 'Maker')
                         ['intervention']['effect'], 'one_role_slot_restores_feasibility')

    def test_serial_chain_beats_any_staffing_intervention_and_reports_arithmetic(self):
        self.start([('a', 'Maker', []), ('b', 'Maker', ['a'])])
        self.edit('workers', 2)
        self.edit('staff', 'Maker', 1)
        self.edit('effort', 'a', 2)
        self.edit('deadline', 'b', 2)
        decision = self.call('deadline-check', '--role-slot', 'Maker')
        for result in (decision['baseline'], decision['intervention']['result']):
            self.assertEqual(result['status'], 'infeasible')
            self.assertEqual(result['certificate'], {'kind': 'dependency_length', 'task': 'b',
                                                     'due': 2, 'earliest_ignoring_capacity': 3})

    def test_more_role_capacity_cannot_invalidate_a_checked_witness(self):
        self.start([('a', 'Maker', []), ('a2', 'Maker', ['a']), ('a3', 'Maker', ['a2']),
                    ('b', 'Maker', []), ('b2', 'Maker', ['b']), ('b3', 'Maker', ['b2']),
                    ('c', 'Other', []), ('goal', 'Other', ['c'])])
        for command in [('workers', 2), ('staff', 'Maker', 1), ('deadline', 'goal', 2),
                        ('deadline', 'a3', 40)]:
            self.edit(*command)
        decision = self.call('deadline-check', '--role-slot', 'Maker')
        changed = decision['intervention']['result']
        self.assertEqual(changed['reference_deadlines']['goal']['forecast_finish'], 4)
        self.assertEqual(changed['method'], 'rechecked_baseline_witness')
        self.assertEqual(changed['witness'], decision['baseline']['witness'])

    def test_completed_work_gates_relevant_descendants_and_honors_observed_calendar(self):
        self.start([('a', 'Maker', []), ('b', 'Maker', ['a']), ('other', 'Maker', [])])
        self.edit('deadline', 'a', 2)
        self.edit('deadline', 'b', 12)
        self.edit('open', 'other', 'external', '--owner', 'reviewer')
        path = self.root / 'progress.json'
        path.write_text(json.dumps({'through_wave': 10, 'assignments': [
            {'id': 'a', 'spent': 2, 'remaining': 0, 'completed_wave': 2}]}))
        self.edit('observe', path)
        result = self.call('deadline-check')
        self.assertEqual(result['baseline']['gates'], {'a': 'awaiting_acceptance'})
        self.assertEqual(result['historical_deadlines']['a']['late_by_max'], 0)
        self.edit('accept', 'a')
        self.edit('outage', 'Maker', 11, 11)
        result = self.call('deadline-check')
        self.assertEqual(result['required_assignments'], ['b'])
        self.assertEqual(result['baseline']['witness']['segments'], {'b': [[12, 12]]})
        self.edit('open', 'b', 'unknown-date', '--owner', 'reviewer')
        held = self.call('deadline-check')['baseline']
        self.assertEqual((held['status'], held['gates']), ('unknown', {'b': 'open_exception'}))
        self.edit('clear-deadline', 'b')
        self.assertEqual(self.call('deadline-check')['baseline']['status'], 'no_outstanding_deadlines')

    def test_dependencies_requiring_fresh_estimates_are_unknown_until_rechecked(self):
        self.start([('a', 'Maker', []), ('b', 'Maker', ['a']), ('c', 'Maker', [])])
        self.edit('accept', 'a')
        path = self.root / 'partial.json'
        path.write_text(json.dumps({'through_wave': 1, 'assignments': [
            {'id': 'b', 'spent': 1, 'remaining': 1}]}))
        self.edit('observe', path)
        self.edit('deadline', 'b', 3)
        self.edit('depend', 'b', '--on', 'a', '--on', 'c')
        self.assertEqual(self.call('deadline-check')['baseline']['gates'], {'b': 'needs_recheck'})
        self.edit('accept', 'c')
        self.edit('observe', path)
        restored = self.call('deadline-check')['baseline']
        self.assertEqual(restored['witness']['segments'], {'b': [[2, 2]]})

    def test_search_limits_are_unknown_and_never_evidence_against_feasibility(self):
        tasks = [('P', 'Role', []), ('C', 'Role', ['P']), ('B', 'Role', [])]
        state = initial_state(routing_plan(tasks), '')
        state['efforts']['B'] = 2
        state['deadlines'] = {'B': 40, 'C': 2}
        self.assertEqual(deadline_check(state)['baseline']['reason'], 'search_scope_limit')
        # This larger model has a simple feasible serial schedule P1, C2, then seven
        # independent two-wave tasks in waves 3–16. The search budget cannot refute it.
        tasks = [('P', 'Role', []), ('C', 'Role', ['P'])] + [(f'B{i}', 'Role', []) for i in range(7)]
        large = initial_state(routing_plan(tasks), '')
        large['workers'] = 2
        large['efforts'] = {key: 2 for key, _, _ in tasks[2:]}
        large['deadlines'] = {key: 32 for key, _, _ in tasks[2:]}
        large['deadlines']['C'] = 2
        result = deadline_check(large)['baseline']
        self.assertEqual((result['status'], result['reason'], result['transitions']),
                         ('unknown', 'transition_limit', 60000))

    def test_independent_assignment_slot_oracle_matches_seeded_small_joint_deadlines(self):
        rng = random.Random(13471)
        for case in range(96):
            tasks = []
            for i in range(rng.randint(2, 4)):
                tasks.append((str(i), rng.choice(('A', 'B')), [p[0] for p in tasks if rng.randrange(4) == 0]))
            state = initial_state(routing_plan(tasks), '')
            state['workers'] = rng.randint(1, 2)
            state['efforts'] = {key: rng.randint(1, 2) for key, _, _ in tasks}
            state['deadlines'] = {key: rng.randint(1, 5) for key, _, _ in tasks}
            state['role_caps'] = {'A': 1, 'B': rng.randint(0, 2)}
            state['outages'] = {'A': [[2, 2]]} if case % 3 == 0 else {}
            intervention_role = tasks[0][1]
            decision = deadline_check(state, intervention_role)
            for delta, outcome in [(0, decision['baseline']), (1, decision['intervention']['result'])]:
                caps = state['role_caps'].copy()
                caps[intervention_role] = min(state['workers'], caps[intervention_role] + delta)
                answer = placement_oracle(tasks, state['efforts'], state['deadlines'], state['workers'],
                                          caps, state['outages'])
                self.assertEqual(outcome['status'], 'feasible' if answer else 'infeasible', (case, delta))
                if answer:
                    # Inspect the returned placements independently of the production witness checker.
                    actual = {k: [wave for lo, hi in spans for wave in range(lo, hi + 1)]
                              for k, spans in outcome['witness']['segments'].items()}
                    for k, role, parents in tasks:
                        self.assertEqual(len(actual[k]), state['efforts'][k])
                        self.assertEqual(actual[k], sorted(set(actual[k])))
                        self.assertTrue(all(1 <= wave <= state['deadlines'][k] for wave in actual[k]))
                        self.assertTrue(all(max(actual[p]) < min(actual[k]) for p in parents))
                        for wave in actual[k]:
                            self.assertFalse(any(lo <= wave <= hi for lo, hi in state['outages'].get(role, [])))
                            simultaneous = [r for key, r, _ in tasks if wave in actual[key]]
                            self.assertLessEqual(len(simultaneous), state['workers'])
                            self.assertLessEqual(simultaneous.count(role), caps.get(role, state['workers']))
