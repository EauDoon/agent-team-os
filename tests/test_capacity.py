import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.inspect_records import compare_plans, inspect_capacity
from scripts.workflows import RecordError

ROOT = Path(__file__).resolve().parents[1]

def plan():
    p = json.loads((ROOT/'templates/routing-plan.json').read_text(encoding='utf-8'))
    p.pop('budget')
    first = p['assignments'][0]
    p['assignments'] = []
    for name, deps in [('a',[]), ('b',['a']), ('c',['a']), ('d',['a','b','c']), ('e',[])]:
        item = copy.deepcopy(first)
        item.update(id=name,output='out-'+name,depends_on=deps)
        p['assignments'].append(item)
    return p

class CapacityTests(unittest.TestCase):
    def test_diamond_independent_short_branch(self):
        p=plan(); r=inspect_capacity(p, workers=2, focus='b')
        self.assertEqual(r['dependency_lower_bound'],3)
        self.assertEqual(r['critical_assignments'],list('abcd'))
        self.assertEqual(r['slack_waves']['e'],2)
        self.assertEqual(r['capacity_lower_bound'],3)
        self.assertEqual(r['schedule'],[['a','e'],['b','c'],['d']])
        self.assertEqual(r['capacity_scenarios'],{'1':5,'2':3,'4':3})
        self.assertEqual(r['idle_worker_slots'],1)
        self.assertEqual(r['redundant_direct_edges'],{'d':['a']})
        self.assertEqual(r['focus']['prerequisites'],['a'])
        self.assertEqual(r['focus']['dependent_outputs'],[{'assignment':'d','output':'out-d'}])
        self.assertEqual(r['role_load']['Analyst'],list('abcde'))
        p['assignments'].reverse()
        self.assertEqual(r,inspect_capacity(p,workers=2,focus='b'))

    def test_checkpoint_and_no_work(self):
        r=inspect_capacity(plan(), accepted=['a'],blocked=['c'],workers=1)
        self.assertEqual(r['blocker_impact'],{'c':['d']})
        self.assertFalse(r['completes_all_unaccepted'])
        self.assertEqual(r['held'],['c','d'])
        r=inspect_capacity(plan(),accepted=list('abcde'))
        self.assertEqual((r['schedule'],r['capacity_lower_bound'],r['critical_path']),([],0,[]))
        for kwargs in [{'workers':0},{'focus':'unknown'},{'accepted':['d']}]:
            with self.assertRaises(RecordError):
                inspect_capacity(plan(),**kwargs)

    def test_invalidation_rebuilds_capacity_under_remaining_holds(self):
        result = inspect_capacity(plan(), accepted=list('abcde'), invalidate=['b'], blocked=['d'])
        self.assertEqual(result['invalidated'], ['b', 'd'])
        self.assertEqual(result['schedule'], [['b']])
        self.assertEqual(result['held'], ['d'])
        self.assertEqual(result['role_load'], {'Analyst': ['b']})
        self.assertEqual(result['critical_path'], ['b'])
        with self.assertRaises(RecordError):
            inspect_capacity(plan(), accepted=['a'], invalidate=['b'])

    def test_focused_release_replays_the_required_holds_and_keeps_unrelated_work_held(self):
        p = plan()
        original = copy.deepcopy(p)
        result = inspect_capacity(p, blocked=['c', 'b', 'e'], workers=2, focus='d', release_impact=True)
        self.assertEqual(result['schedule'], [['a']])
        self.assertEqual(result['focus_release'], {
            'release': ['b', 'c'], 'keep': ['e'], 'returns_to_scope': ['b', 'c', 'd'],
            'schedule': [['a'], ['b', 'c'], ['d']], 'focus_wave': 3,
        })
        for remaining in (['b', 'e'], ['c', 'e']):
            self.assertIn('d', inspect_capacity(p, blocked=remaining)['held'])
        done = inspect_capacity(p, accepted=['a'], focus='a', blocked=['b'], release_impact=True)
        self.assertEqual(done['focus_release']['focus_wave'], 0)
        self.assertEqual(done['focus_release']['release'], [])
        self.assertEqual(p, original)

    def test_delay_gate_catches_a_late_output_inside_an_unchanged_finish(self):
        p = plan()
        with tempfile.TemporaryDirectory() as directory:
            old, new = (Path(directory) / name for name in ('before.json', 'after.json'))
            old.write_text(json.dumps(p), encoding='utf-8')
            p['assignments'][-1]['depends_on'] = ['a']
            new.write_text(json.dumps(p), encoding='utf-8')
            cmd = [sys.executable, 'scripts/inspect_records.py', 'compare-plans', str(old), str(new)]
            for limit, expected in [(0, 1), (1, 0), (-1, 1)]:
                result = subprocess.run([*cmd, '--max-task-delay', str(limit)], cwd=ROOT,
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if limit == 0:
                    report = json.loads(result.stdout)['inspection']
                    self.assertEqual(report['capacity_impact']['change_waves'], 0)
                    self.assertEqual(report['task_delays'], [{'id': 'e', 'before': 1, 'after': 2, 'delay': 1}])
            reopened = subprocess.run([*cmd, '--accepted', 'e', '--max-task-delay', '1'], cwd=ROOT,
                                      capture_output=True, text=True, timeout=5)
            self.assertEqual(reopened.returncode, 1)
            self.assertEqual(json.loads(reopened.stdout)['inspection']['task_delays'],
                             [{'id': 'e', 'before': 0, 'after': 2, 'delay': 2}])

    def test_individual_release_matches_independent_schedule_replays(self):
        for blocked in (['a', 'c'], ['b', 'c'], ['b'], []):
            result = inspect_capacity(plan(), blocked=blocked, release_impact=True)
            self.assertEqual(set(result['release_impact']), set(blocked))
            for key, row in result['release_impact'].items():
                other = [item for item in blocked if item != key]
                actual = inspect_capacity(plan(), blocked=other)
                freed = set(result['held']) - set(actual['held'])
                self.assertEqual(row['returns_to_scope'], sorted(freed))
                first_wave = set(actual['schedule'][0]) if actual['schedule'] else set()
                self.assertEqual(row['immediately_ready'], sorted(freed & first_wave))

    def test_capacity_cli_reopens_and_distinguishes_overlapping_holds(self):
        cmd = [sys.executable, 'scripts/inspect_records.py', 'capacity', 'templates/routing-plan.json',
               '--accepted', 'requirements', '--accepted', 'build', '--invalidate', 'requirements',
               '--blocked', 'requirements', '--blocked', 'build', '--release-impact']
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True)
        row = json.loads(result.stdout)['inspection']
        self.assertEqual(row['invalidated'], ['build', 'requirements'])
        self.assertEqual(row['schedule'], [])
        self.assertEqual(row['release_impact']['build']['returns_to_scope'], [])
        self.assertEqual(row['release_impact']['requirements']['immediately_ready'], ['requirements'])

    def test_packaged_entry_and_cap_warning(self):
        cmd=[sys.executable,'scripts/inspect_records.py','capacity','templates/routing-plan.json','--workers','3']
        r=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        row=json.loads(r.stdout)['inspection']
        self.assertTrue(row['above_declared_cap'])
        self.assertEqual(row['budget_assumption']['headroom_if_one_unit_each'],3)

    def test_recheck_causes_follow_both_graphs_and_distinguish_global_edits(self):
        source = plan()
        edited = copy.deepcopy(source)
        edited['assignments'][0]['brief']['task'] = 'Reconcile the requirements.'
        edited['assignments'][2]['depends_on'] = []
        edited['assignments'][3]['depends_on'] = ['c']
        edited['assignments'] = [item for item in edited['assignments'] if item['id'] != 'b']
        causes = compare_plans(source, edited, explain_rechecks=True)['recheck_causes']
        self.assertEqual(causes['assignments'], {'a': ['a'], 'c': ['a', 'c'], 'd': ['a', 'b', 'c', 'd']})
        self.assertEqual(causes['plan_fields'], [])
        edited['objective'] = 'Review the revised plan.'
        causes = compare_plans(source, edited, explain_rechecks=True)['recheck_causes']
        self.assertEqual(causes['plan_fields'], ['objective'])
        self.assertEqual(causes['assignments']['e'], [])

    def test_capacity_impact_reopens_affected_work_and_preserves_other_acceptances(self):
        source = plan()
        edited = copy.deepcopy(source)
        edited['assignments'][1]['brief']['task'] = 'Review the changed data.'
        with tempfile.TemporaryDirectory() as directory:
            left, right = [Path(directory) / name for name in ('before', 'after')]
            left.write_text(json.dumps(source), encoding='utf-8')
            right.write_text(json.dumps(edited), encoding='utf-8')
            args = [sys.executable, 'scripts/inspect_records.py', 'compare-plans', str(left), str(right),
                    '--accepted', 'a', '--accepted', 'b', '--accepted', 'c', '--accepted', 'e',
                    '--capacity-impact', '--explain-rechecks']
            output = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True)
            report = json.loads(output.stdout)['inspection']
            self.assertEqual(report['current_plan']['accepted'], ['a', 'c', 'e'])
            impact = report['capacity_impact']
            self.assertEqual(impact['before']['finish_wave'], {'d': 1})
            self.assertEqual(impact['after']['finish_wave'], {'b': 1, 'd': 2})
            self.assertEqual(impact['entered_schedule'], ['b'])
            self.assertEqual(impact['finish_changes'], {'d': 1})
            self.assertEqual(impact['change_waves'], 1)
            self.assertEqual(report['recheck_causes']['assignments']['d'], ['b'])
            self.assertEqual(json.loads(left.read_bytes()), source)
            self.assertEqual(json.loads(right.read_bytes()), edited)

    def test_wire_marker_alone_is_not_a_scope_change(self):
        p=plan(); revised=copy.deepcopy(p)
        revised['assignments'][0]['brief']['role_brief_version']='agent-team-role-brief/v0.1'
        result=compare_plans(p,revised)
        self.assertTrue(result['changed'])
        self.assertEqual(result['recheck_assignments'],[])
        revised['assignments'][0]['brief']['task']='Develop a different output.'
        self.assertEqual(compare_plans(p,revised)['recheck_assignments'],list('abcd'))
