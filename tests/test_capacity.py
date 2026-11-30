import copy
import json
from pathlib import Path
import subprocess
import sys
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

    def test_packaged_entry_and_cap_warning(self):
        cmd=[sys.executable,'scripts/inspect_records.py','capacity','templates/routing-plan.json','--workers','3']
        r=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        row=json.loads(r.stdout)['inspection']
        self.assertTrue(row['above_declared_cap'])
        self.assertEqual(row['budget_assumption']['headroom_if_one_unit_each'],3)

    def test_wire_marker_alone_is_not_a_scope_change(self):
        p=plan(); revised=copy.deepcopy(p)
        revised['assignments'][0]['brief']['role_brief_version']='agent-team-role-brief/v0.1'
        result=compare_plans(p,revised)
        self.assertTrue(result['changed'])
        self.assertEqual(result['recheck_assignments'],[])
        revised['assignments'][0]['brief']['task']='Develop a different output.'
        self.assertEqual(compare_plans(p,revised)['recheck_assignments'],list('abcd'))
