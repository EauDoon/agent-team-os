"""Black-box local case decisions, raw journal and planning revision invariants."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts/planner.py'
ACTOR = ('--actor', 'reviewer', '--reason', 'synthetic investigation')


class EffortCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.source.cleanup)
        cls.base = Path(cls.source.name) / 'baseline.sqlite'
        args = [('init', ROOT / 'examples/deadline-extension-plan.json'),
                ('observe', ROOT / 'examples/effort-opening.json', '--expect', 1),
                ('observe', ROOT / 'examples/effort-closing.json', '--expect', 2),
                ('workers', 2, '--expect', 3), ('outage', 'Maker', 3, 3, '--expect', 4)]
        for command in args:
            subprocess.run([sys.executable, CLI, cls.base, *map(str, command), *ACTOR],
                           check=True, capture_output=True, timeout=45)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / 'case.sqlite'
        with closing(sqlite3.connect(self.base)) as source, closing(sqlite3.connect(self.db)) as db:
            source.backup(db)

    def process(self, *args):
        return subprocess.run([sys.executable, CLI, self.db, *map(str, args)],
                              cwd=self.work, capture_output=True, text=True, timeout=45)

    def call(self, *args, ok=True):
        p = self.process(*args)
        self.assertEqual(p.returncode, 0 if ok else 1, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def case(self, *args, ok=True):
        return self.call('effort-case', *args, ok=ok)

    def open(self, key='incident', head=5, calendar=5, ok=True):
        return self.case('open', key, '--evidence-revision', 3, '--calendar-revision', calendar,
                         '--owner', 'coordinator', '--expect', head, *ACTOR, ok=ok)

    def terminal(self, action, head, ok=True):
        return self.case(action, 'incident', '--expect', head, *ACTOR, ok=ok)

    def edit(self, head, *args):
        return self.call(*args, '--expect', head, *ACTOR)

    def sql(self, query):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(query).fetchall()

    def test_follow_up_triage_uses_each_opening_calendar(self):
        self.assertEqual(self.case('triage')['cases'], [])
        self.open('A', calendar=1)
        self.open('B')
        self.edit(5, 'amend', ROOT / 'examples/effort-correction.json')
        saved = self.db.read_bytes()
        current = self.case('triage')
        self.assertEqual(current['counts'], {'eligible': 1, 'shortfall': 1, 'inconclusive': 0})
        self.assertEqual([(r['key'], r['calendar_revision'], r['shortfall'], r['decision'])
                          for r in current['cases']], [('A', 1, 1, 'shortfall'), ('B', 5, 0, 'eligible')])
        self.assertEqual(self.case('triage', '--as-of', 5)['counts']['shortfall'], 2)
        self.assertEqual(self.case('triage', '--as-of', 4)['cases'], [])
        self.case('triage', '--as-of', 7, ok=False)
        self.assertEqual(self.db.read_bytes(), saved)

    def test_follow_up_recurrence_requires_later_evidence_and_resolution(self):
        self.open('A', calendar=1)
        self.case('withdraw', 'A', '--expect', 5, *ACTOR)
        self.open()
        self.edit(5, 'amend', ROOT / 'examples/effort-correction.json')
        self.terminal('close', 6)
        self.edit(6, 'restore', 5)
        saved = self.db.read_bytes()
        found = self.case('recurrences')
        self.assertEqual(found['counts'], {'still_fits': 0, 'returned': 1, 'inconclusive': 0})
        self.assertEqual([(r['key'], r['decision'], r['shortfall'], r['resolved_revision'])
                          for r in found['cases']], [('incident', 'returned', 1, 6)])
        self.assertEqual(self.case('recurrences', '--as-of', 6)['cases'], [])
        self.assertEqual(self.case('triage')['cases'], [])
        self.assertEqual(self.case('show', 'incident')['case']['status'], 'resolved')
        self.assertEqual(self.db.read_bytes(), saved)

    def test_atomic_upgrade_and_unchanged_planning_history(self):
        before = self.db.read_bytes()
        self.assertEqual(self.case('list')['cases'], [])
        self.open(calendar=4, ok=False)
        self.open(head=4, ok=False)
        self.assertEqual(before, self.db.read_bytes())
        original = self.sql('SELECT * FROM revisions ORDER BY scenario,revision')
        event = self.open()['event']
        self.assertEqual((event['owner'], event['evidence_revision'], event['calendar_revision']),
                         ('coordinator', 3, 5))
        self.assertEqual(event['proof']['shortfall'], 1)
        self.assertEqual(self.sql('PRAGMA user_version'), [(3,)])
        self.assertEqual(self.sql('SELECT * FROM revisions ORDER BY scenario,revision'), original)
        active = self.db.read_bytes()
        self.open(key='same-pins', ok=False)
        self.case('open', 'equivalent', '--evidence-revision', 4, '--calendar-revision', 5,
                  '--owner', 'coordinator', '--expect', 5, *ACTOR, ok=False)
        self.open(ok=False)
        self.terminal('close', 5, ok=False)
        self.assertEqual(active, self.db.read_bytes())

    def test_backup_keeps_case_journal_independent_of_later_decisions(self):
        self.open()
        opened = self.case('show', 'incident')
        output = self.work / 'saved.sqlite'
        receipt = self.call('backup', '--output', output)
        self.assertEqual((receipt['workspace_format'], receipt['effort_cases']), (3, 1))
        self.terminal('withdraw', 5)
        self.db = output
        self.assertEqual(self.case('show', 'incident'), opened)
        self.terminal('withdraw', 5)

    def test_closed_cohort_excludes_new_claims_and_preserves_fixed_calendar(self):
        self.open()
        self.edit(5, 'remove-outage', 'Maker', 3, 3)
        self.assertEqual(self.call('effort-reconciliation', '--revision', 6, '--calendar-revision', 6)['status'], 'fits')
        self.terminal('close', 6, ok=False)
        new = self.work / 'new.json'
        new.write_text(json.dumps(dict(through_wave=3, assignments=[dict(id='criteria', spent=3, remaining=1)])))
        self.edit(6, 'observe', new)
        self.edit(7, 'amend', ROOT / 'examples/effort-correction.json')
        whole = self.call('effort-reconciliation', '--revision', 8, '--calendar-revision', 5)
        self.assertEqual(whole['status'], 'shortfall')
        review = self.case('review', 'incident')
        self.assertTrue(review['eligible_evidence'])
        self.assertEqual((review['study']['required'], review['study']['maximum_placeable']), (3, 3))
        self.terminal('close', 7, ok=False)
        ending = self.terminal('close', 8)['event']
        self.assertEqual((ending['status'], ending['disposition']), ('resolved', 'verified_fit'))
        self.assertEqual(self.case('list')['cases'], [])
        self.edit(8, 'restore', 5)
        self.assertFalse(self.case('review', 'incident')['eligible_evidence'])
        self.assertTrue(self.case('review', 'incident', '--as-of', 8)['eligible_evidence'])
        self.assertEqual(self.case('show', 'incident')['case']['ending'], ending)
        self.assertEqual(self.sql('PRAGMA user_version'), [(3,)])
        self.terminal('withdraw', 9, ok=False)

    def test_zero_correction_distinguished_from_erasure_and_withdrawal(self):
        self.open()
        self.edit(5, 'restore', 1)
        data = self.db.read_bytes()
        self.case('review', 'incident', ok=False)
        self.terminal('close', 6, ok=False)
        self.assertEqual(data, self.db.read_bytes())
        self.call('fork', 'trial', '--revision', 5, *ACTOR)
        self.assertEqual(self.call('--scenario', 'trial', 'effort-case', 'list')['cases'], [])
        self.edit(6, 'restore', 5)
        self.edit(7, 'amend', self.make_zero())
        event = self.terminal('close', 8)['event']
        self.assertEqual(event['disposition'], 'corrected_to_zero')
        self.assertEqual(event['proof']['required'], 0)
        self.assertEqual({(r['assignment'], r['before'], r['after'], r['effective_report']['revision'])
                          for r in event['adjustments']}, {('approval', 2, 0, 8), ('build', 2, 0, 8)})

    def make_zero(self):
        file = self.work / 'zero.json'
        file.write_text(json.dumps(dict(through_wave=3, assignments=[
            dict(id=k, spent=0, remaining=1) for k in ('build', 'approval')])))
        return file

    def test_racing_close_withdraw_and_corrupt_case_rejection(self):
        self.open()
        self.edit(5, 'amend', ROOT / 'examples/effort-correction.json')
        def finish(action):
            return self.process('effort-case', action, 'incident', '--expect', 6, *ACTOR)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(finish, ('close', 'withdraw')))
        self.assertEqual(sorted(p.returncode for p in results), [0, 1])
        self.assertEqual(self.sql('SELECT stage FROM effort_case_events ORDER BY stage'), [(0,), (1,)])
        case = self.case('show', 'incident')['case']
        self.assertIn(case['status'], ('resolved', 'withdrawn'))
        if case['status'] == 'withdrawn':
            self.assertNotIn('proof', case['ending'])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE effort_case_events SET body='{}' WHERE stage=0")
        before = self.db.read_bytes()
        self.case('show', 'incident', ok=False)
        self.terminal('close', 6, ok=False)
        self.assertEqual(before, self.db.read_bytes())

    def test_withdraw_records_only_disposition_and_original_evidence(self):
        opening = self.open()['event']
        withdrawn = self.terminal('withdraw', 5)['event']
        self.assertEqual(withdrawn['status'], 'withdrawn')
        self.assertNotIn('proof', withdrawn)
        self.assertEqual(self.case('show', 'incident')['case']['opening'], opening)
        self.assertEqual(self.case('list', '--status', 'withdrawn')['cases'][0]['key'], 'incident')
