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

from scripts.deadline_check import deadline_check, deadline_staffing
from scripts.deadline_extension import deadline_extension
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

    def test_deadline_staffing_matches_placements_and_respects_budget_and_holds(self):
        tasks = [('a', 'Maker', []), ('b', 'Maker', []), ('c', 'Reviewer', ['a', 'b'])]
        self.start(tasks)
        self.assertEqual(self.call('deadline-staffing')['status'], 'no_outstanding_deadlines')
        self.edit('deadline', 'c', 2)
        self.edit('open', 'a', 'wait', '--owner', 'planner')
        original = self.db.read_bytes()
        held = self.call('deadline-staffing')
        self.assertEqual((held['status'], held['minimum_workers']), ('unknown', None))
        self.assertEqual(held['trials'][0]['gates'], {'a': 'open_exception'})
        saved = self.call('deadline-staffing', '--revision', 2)
        self.assertEqual((saved['status'], saved['minimum_workers']), ('minimum_found', 2))
        self.assertEqual(saved['trials'][1]['witness']['due_finishes'], {'c': 2})
        self.assertEqual(self.db.read_bytes(), original)
        for cap in (1, 2, 3):
            for due in (1, 2, 3, 4):
                state = initial_state(routing_plan(tasks), '')
                state['deadlines'] = {'c': due}
                state['role_caps']['Maker'] = cap
                state['efforts']['b'] = 2
                expected = next((w for w in range(1, 4) if placement_oracle(
                    tasks, {'a': 1, 'b': 2, 'c': 1}, {'c': due}, w, {'Maker': cap}, {})), None)
                self.assertEqual(deadline_staffing(state)['minimum_workers'], expected)
        budget = json.loads((ROOT / 'templates/routing-plan.json').read_text(encoding='utf-8'))['budget']
        budget['max_parallel'] = 1.0
        state = initial_state({**routing_plan(tasks), 'budget': budget}, '')
        state['deadlines'] = {'c': 2}
        capped = deadline_staffing(state)
        self.assertEqual((capped['status'], capped['worker_limit'], capped['minimum_workers']), ('infeasible', 1, None))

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
        study = deadline_staffing(state)
        self.assertEqual((study['status'], study['minimum_workers'], len(study['trials'])), ('unknown', None, 1))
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

    def competing_dates(self):
        self.call('init', ROOT / 'examples/deadline-extension-plan.json', *self.actor)
        for task in ('approval', 'build', 'criteria', 'review'):
            self.edit('deadline', task, 3 if task == 'review' else 1)

    def test_joint_dates_all_tied_relief_options_keep_prerequisites(self):
        self.competing_dates()
        saved = self.db.read_bytes()
        result = self.call('deadline-relief', '--protect', 'review')
        self.assertTrue(result['options_complete'])
        self.assertEqual(result['minimum_dates'], 2)
        self.assertEqual([tuple(x['relax']) for x in result['options']],
                         list(itertools.combinations(('approval', 'build', 'criteria'), 2)))
        for row in result['options']:
            times = row['witness']['segments']
            self.assertLess(times['criteria'][-1][1], times['review'][0][0])
        self.call('deadline-relief', '--protect', 'review', '--protect', 'review', ok=False)
        self.assertEqual(self.db.read_bytes(), saved)

    def test_joint_dates_common_shift_respects_protected_review_and_holds(self):
        self.competing_dates()
        args = ('deadline-shift', '--max-waves', 4)
        protected = (*args, '--protect', 'review')
        self.assertEqual(self.call(*args)['minimum_waves'], 2)
        self.assertEqual(self.call(*protected)['minimum_waves'], 3)
        self.edit('open', 'criteria', 'pause', '--owner', 'ops')
        self.assertEqual(self.call(*protected)['status'], 'unknown')
        self.assertEqual(self.call('deadline-relief', '--protect', 'review')['status'], 'unknown')
        self.assertEqual(self.call(*protected, '--revision', 5)['minimum_waves'], 3)
        self.call('deadline-shift', '--max-waves', 13, ok=False)

    def test_minimum_extension_protects_peers_and_refutes_greedy_date(self):
        tasks = [('A', 'Maker', []), ('B', 'Maker', []), ('P', 'Maker', []), ('C', 'Maker', ['P'])]
        self.start(tasks)
        for cmd in [('effort', 'B', 2), ('deadline', 'A', 1), ('deadline', 'B', 6), ('deadline', 'C', 2)]:
            self.edit(*cmd)
        original_bytes = self.db.read_bytes()
        result = self.call('deadline-extension', 'C', '--latest', 6, '--revision', self.rev)
        self.assertEqual(result['original_reference']['C']['forecast_finish'], 5)
        self.assertEqual((result['status'], result['checked_offer']['due_wave'],
                          result['checked_offer']['additional_waves']), ('minimum_extension', 3, 1))
        self.assertEqual(result['earliest_not_ruled_out'], 3)
        self.assertEqual(result['ruled_out']['through_wave'], 2)
        self.assertEqual(result['protected_deadlines'], {'A': 1, 'B': 6})
        finish = result['checked_offer']['witness']['due_finishes']
        self.assertEqual((finish['A'], finish['C']), (1, 3))
        self.assertLessEqual(finish['B'], 6)
        self.assertEqual(self.db.read_bytes(), original_bytes)
        work = {key: 2 if key == 'B' else 1 for key, _, _ in tasks}
        for date in (2, 3):
            choice = placement_oracle(tasks, work, {'A': 1, 'B': 6, 'C': date}, 1, {}, {})
            self.assertEqual(choice is not None, date == 3)

    def test_peer_failure_versus_window_limit_and_outage_boundary(self):
        self.start([('A', 'Maker', []), ('P', 'Maker', []), ('C', 'Review', ['P'])])
        for cmd in [('deadline', 'A', 1), ('deadline', 'C', 2), ('outage', 'Review', 3, 3)]:
            self.edit(*cmd)
        before = self.rev
        limited = self.call('deadline-extension', 'C', '--latest', 3)
        self.assertEqual(limited['status'], 'no_feasible_date_in_window')
        self.assertEqual(limited['ruled_out']['through_wave'], 3)
        just_fits = self.call('deadline-extension', 'C', '--latest', 4)
        self.assertEqual(just_fits['checked_offer']['witness']['segments']['C'], [[4, 4]])
        self.edit('effort', 'A', 2)
        invalid_peer = self.call('deadline-extension', 'C', '--latest', 1000)
        self.assertEqual(invalid_peer['status'], 'protected_deadlines_infeasible')
        self.assertEqual(invalid_peer['peer_certificate']['task'], 'A')
        self.assertIsNone(invalid_peer['checked_offer'])
        self.assertEqual(self.call('deadline-extension', 'C', '--latest', 4, '--revision', before), just_fits)

    def test_unproved_minimum_returns_only_checked_upper_or_no_offer(self):
        # B's distant peer deadline keeps exact search outside the supported horizon.
        # B1-2,P3,C4 is valid; P1,C2,B3-4 is also valid but the model cannot certify its minimum here.
        tasks = [('P', 'Role', []), ('C', 'Role', ['P']), ('B', 'Role', [])]
        self.start(tasks)
        for cmd in [('effort', 'B', 2), ('deadline', 'C', 1), ('deadline', 'B', 40)]:
            self.edit(*cmd)
        upper = self.call('deadline-extension', 'C', '--latest', 5)
        self.assertEqual(upper['status'], 'feasible_upper_bound')
        self.assertEqual((upper['earliest_not_ruled_out'], upper['checked_offer']['due_wave']), (2, 4))
        self.assertEqual(upper['checked_offer']['source'], 'original_forecast_rechecked')
        self.assertEqual(upper['limiting_reason'], 'inconclusive_schedule_checks')
        self.assertTrue(any(p.get('reason') == 'search_scope_limit' for p in upper['date_checks']))
        unresolved = self.call('deadline-extension', 'C', '--latest', 2)
        self.assertEqual(unresolved['status'], 'unknown')
        self.assertIsNone(unresolved['checked_offer'])
        self.assertEqual(unresolved['ruled_out']['through_wave'], 1)

    def test_source_deadline_may_stand_even_when_current_greedy_order_misses(self):
        self.start([('B', 'Role', []), ('P', 'Role', []), ('C', 'Role', ['P'])])
        for cmd in [('effort', 'B', 2), ('deadline', 'C', 2), ('deadline', 'B', 4)]:
            self.edit(*cmd)
        result = self.call('deadline-extension', 'C', '--latest', 6)
        self.assertEqual(result['original_reference']['C']['forecast_finish'], 4)
        self.assertEqual(result['status'], 'original_date_feasible')
        self.assertEqual(result['checked_offer']['additional_waves'], 0)
        self.assertEqual(len(result['date_checks']), 1)

    def test_observed_cutoff_and_blockers_do_not_turn_into_new_dates(self):
        self.start([('A', 'Maker', []), ('C', 'Maker', ['A'])])
        self.edit('deadline', 'A', 1)
        self.edit('deadline', 'C', 2)
        path = self.root / 'work.json'
        path.write_text(json.dumps({'through_wave': 100, 'assignments': [
            {'id': 'A', 'spent': 1, 'remaining': 0, 'completed_wave': 1}]}))
        self.edit('observe', path)
        self.call('deadline-extension', 'A', '--latest', 101, ok=False)
        gated = self.call('deadline-extension', 'C', '--latest', 101)
        self.assertEqual((gated['status'], gated['gates']), ('unknown', {'A': 'awaiting_acceptance'}))
        self.edit('accept', 'A')
        proof = self.call('deadline-extension', 'C', '--latest', 100000)
        self.assertEqual((proof['status'], proof['checked_offer']['due_wave']), ('minimum_extension', 101))
        self.assertEqual(proof['ruled_out']['through_wave'], 100)
        self.assertEqual(proof['protected_deadlines'], {})
        self.assertEqual(proof['checked_offer']['witness']['segments'], {'C': [[101, 101]]})
        self.call('deadline-extension', 'not-in-plan', '--latest', 3, ok=False)
        self.call('deadline-extension', 'C', '--latest', 1, ok=False)
        self.call('deadline-extension', 'C', '--latest', 2**53, ok=False)
        self.call('deadline-extension', 'C', '--latest', 1000, '--revision', 2**63, ok=False)

    def test_peer_check_keeps_target_as_required_ancestor(self):
        self.start([('T', 'Author', []), ('peer', 'Review', ['T'])])
        self.edit('deadline', 'T', 1)
        self.edit('deadline', 'peer', 2)
        self.edit('effort', 'T', 2)
        result = self.call('deadline-extension', 'T', '--latest', 10)
        self.assertEqual(result['status'], 'protected_deadlines_infeasible')
        self.assertEqual(result['peer_certificate'], {'kind': 'dependency_length', 'task': 'peer',
                                                     'due': 2, 'earliest_ignoring_capacity': 3})

    def test_oracle_minimum_matches_single_target_and_protects_each_peer(self):
        rng = random.Random(907261)
        for case in range(96):
            tasks = []
            for i in range(rng.randint(2, 4)):
                tasks.append((str(i), rng.choice(('A', 'B')), [p[0] for p in tasks if rng.randrange(5) == 0]))
            work = {k: rng.randint(1, 2) for k, _, _ in tasks}
            due = {k: rng.randint(1, 5) for k, _, _ in tasks}
            target = rng.choice(tasks)[0]
            original = due[target]
            latest = max(original, rng.randint(3, 7))
            state = initial_state(routing_plan(tasks), '')
            state.update(efforts=work, deadlines=due, workers=rng.randint(1, 2),
                         role_caps={'A': rng.randint(0, 2)}, outages={'B': [[2, 2]]} if case % 4 == 0 else {})
            args = (state['workers'], state['role_caps'], state['outages'])
            proof = deadline_extension(state, target, latest)
            feasible = [d for d in range(original, latest + 1)
                        if placement_oracle(tasks, work, {**due, target: d}, *args)]
            if not feasible:
                self.assertIn(proof['status'], ('no_feasible_date_in_window', 'protected_deadlines_infeasible'), case)
                self.assertIsNone(proof['checked_offer'])
                continue
            earliest = min(feasible)
            expected = 'original_date_feasible' if earliest == original else 'minimum_extension'
            self.assertEqual((proof['status'], proof['checked_offer']['due_wave']), (expected, earliest), case)
            if earliest > original:
                self.assertEqual(proof['ruled_out']['through_wave'], earliest - 1, case)
            finishes = proof['checked_offer']['witness']['due_finishes']
            for k, d in due.items():
                self.assertLessEqual(finishes[k], earliest if k == target else d, case)
            self.assertEqual(state['deadlines'][target], original)

    def test_verified_peer_witness_can_bound_unresolved_target_minimum(self):
        self.start([('P', 'Role', []), ('C', 'Role', ['P']), ('D', 'Role', ['C']),
                    ('E', 'Role', ['D']), ('F', 'Role', ['E']), ('X', 'Role', []), ('Q', 'Role', ['X'])])
        for task, due in [('X', 1), ('C', 2), ('Q', 8), ('F', 40)]:
            self.edit('deadline', task, due)
        proof = self.call('deadline-extension', 'X', '--latest', 8)
        self.assertEqual(proof['status'], 'feasible_upper_bound')
        self.assertEqual(proof['earliest_not_ruled_out'], 3)
        offer = proof['checked_offer']
        self.assertEqual((offer['due_wave'], offer['source']), (6, 'protected_peer_witness_rechecked'))
        self.assertEqual(offer['witness']['due_finishes'], {'C': 2, 'F': 5, 'Q': 7, 'X': 6})
        self.assertTrue(any(row.get('reason') == 'search_scope_limit' for row in proof['date_checks']))

    def test_real_date_probe_limit_preserves_a_checked_date_and_unproved_interval(self):
        self.start([('P', 'Role', []), ('C', 'Role', ['P']), ('B', 'Role', [])])
        self.edit('effort', 'B', 64)
        self.edit('deadline', 'B', 1000)
        self.edit('deadline', 'C', 1)
        proof = self.call('deadline-extension', 'C', '--latest', 1000)
        self.assertEqual(proof['status'], 'feasible_upper_bound')
        self.assertEqual(proof['limiting_reason'], 'candidate_date_limit')
        self.assertEqual((proof['earliest_not_ruled_out'], proof['checked_offer']['due_wave']), (2, 66))
        self.assertEqual(len(proof['date_checks']), 12)
        self.assertEqual(proof['checked_offer']['witness']['due_finishes'], {'B': 64, 'C': 66})

    def test_guide_plan_can_be_applied_on_a_fork_and_restored_without_changing_the_source(self):
        self.call('init', ROOT / 'examples' / 'deadline-extension-plan.json', *self.actor)
        for args in [('effort', 'build', 2), ('deadline', 'approval', 1),
                     ('deadline', 'build', 6), ('deadline', 'review', 2)]:
            self.edit(*args)
        baseline = self.call('show')
        study = self.call('deadline-extension', 'review', '--latest', 6, '--revision', 5)
        self.assertEqual((study['status'], study['checked_offer']['due_wave']), ('minimum_extension', 3))
        self.call('fork', 'proposal', '--revision', 5, *self.actor)
        self.call('--scenario', 'proposal', 'deadline', 'review', 3, '--expect', 1, *self.actor)
        self.assertEqual(self.call('--scenario', 'proposal', 'deadline-check')['baseline']['status'], 'feasible')
        self.call('--scenario', 'proposal', 'deadline', 'review', 3, '--expect', 1, *self.actor, ok=False)
        self.call('--scenario', 'proposal', 'restore', 1, '--expect', 2, *self.actor)
        self.assertEqual(self.call('--scenario', 'proposal', 'show')['forecast'], baseline['forecast'])
        self.assertEqual(self.call('show'), baseline)
        self.edit('effort', 'approval', 2)
        impossible = self.call('deadline-extension', 'review', '--latest', 100)
        self.assertEqual(impossible['status'], 'protected_deadlines_infeasible')
        self.assertEqual(impossible['peer_certificate']['task'], 'approval')
        self.assertEqual(self.call('deadline-extension', 'review', '--latest', 6, '--revision', 5), study)
