"""Exercise the packaged CLI across process boundaries, with an independent snapshot ledger."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DateAdoption(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'review.sqlite'
        self.operator = ['--actor', 'operator', '--reason', 'synthetic adoption']
        self.call('init', ROOT / 'examples/deadline-extension-plan.json', *self.operator)
        self.edit(1, 'effort', 'build', 2)
        self.edit(2, 'deadline', 'approval', 1)
        self.edit(3, 'deadline', 'build', 6)
        self.edit(4, 'deadline', 'review', 2)
        self.call('fork', 'choice', '--revision', 5, *self.operator)
        self.edit(1, 'deadline', 'review', 3, scenario='choice')

    def process(self, *args, scenario='baseline'):
        return subprocess.run([sys.executable, ROOT / 'scripts/planner.py', self.db, '--scenario',
                               scenario, *map(str, args)], capture_output=True, text=True,
                              cwd=self.db.parent, timeout=30)

    def call(self, *args, ok=True, scenario='baseline'):
        result = self.process(*args, scenario=scenario)
        self.assertEqual(result.returncode, 0 if ok else 1, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def edit(self, rev, *args, scenario='baseline'):
        return self.call(*args, '--expect', rev, *self.operator, scenario=scenario)

    def review(self, rev, source='choice', fork_rev=2, ok=True):
        return self.call('review-date', source, 'review', '--source-revision', fork_rev,
                         '--revision', rev, ok=ok)

    def adopt(self, rev, ok=True):
        return self.call('adopt-date', 'choice', 'review', '--source-revision', 2, '--expect',
                         rev, *self.operator, ok=ok)

    def states(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return {(name, rev): json.loads(body) for name, rev, body
                    in conn.execute('SELECT scenario, revision, snapshot FROM revisions')}

    def refuse(self, rev, status):
        before = self.db.read_bytes()
        self.assertEqual(self.review(rev)['status'], status)
        self.assertIn(status, self.adopt(rev, ok=False)['reason'])
        self.assertEqual(self.db.read_bytes(), before)

    def test_replays_review_preserves_divergence_and_appends_only_one_date(self):
        self.edit(2, 'effort', 'approval', 2, scenario='choice')
        self.edit(3, 'restore', 1, scenario='choice')
        self.edit(5, 'deadline', 'build', 5)
        before = self.states()
        contents = self.db.read_bytes()
        proposal = self.review(6)
        self.assertEqual(self.db.read_bytes(), contents)
        self.assertEqual(proposal['status'], 'ready')
        self.assertEqual(self.review(6, fork_rev=4)['status'], 'no_revised_date')
        witness = proposal['deadline_check']['baseline']['witness']
        self.assertEqual(witness['due_finishes'], {'approval': 1, 'build': 5, 'review': 3})
        self.assertEqual(self.adopt(6)['revision'], 7)
        after = self.states()
        adopted = after.pop(('baseline', 7))
        self.assertEqual(after, before)
        expected = before['baseline', 6]
        expected['deadlines']['review'] = 3
        self.assertEqual(adopted, expected)
        event = self.call('history', '--limit', 1)['events'][0]
        self.assertEqual((event['operation'], event['detail']['decision']), ('deadline', 'adopt-date'))
        self.assertEqual(event['detail']['source_revision'], 2)
        canonical = json.dumps(witness, separators=(',', ':'), sort_keys=True).encode('ascii')
        self.assertEqual(event['detail']['witness_sha256'], hashlib.sha256(canonical).hexdigest())
        self.assertEqual(self.review(6), proposal)
        self.edit(7, 'restore', 6)
        self.assertEqual(self.states()['baseline', 8], self.states()['baseline', 6])

    def test_refuses_divergent_clear_equal_and_blocked_peer(self):
        self.edit(5, 'deadline', 'review', 4)
        self.refuse(6, 'date_conflict')
        self.edit(6, 'clear-deadline', 'review')
        self.refuse(7, 'date_conflict')
        self.edit(7, 'effort', 'approval', 2)
        self.edit(8, 'deadline', 'review', 3)
        self.refuse(9, 'already_matches')
        self.assertNotIn('deadline_check', self.review(9))
        self.edit(9, 'deadline', 'review', 2)
        self.refuse(10, 'infeasible')
        self.edit(10, 'effort', 'approval', 1)
        self.edit(11, 'open', 'criteria', 'hold', '--owner', 'reviewer')
        self.refuse(12, 'unknown')
        self.assertEqual(self.review(12)['deadline_check']['baseline']['gates'], {'criteria': 'open_exception'})

    def test_refuses_settled_work_and_bad_ancestry(self):
        self.call('fork', 'nested', '--revision', 2, *self.operator, scenario='choice')
        self.review(5, 'nested', 1, ok=False)
        self.review(5, 'baseline', 5, ok=False)
        self.review(4, ok=False)
        self.edit(2, 'accept', 'criteria', scenario='choice')
        self.edit(3, 'accept', 'review', scenario='choice')
        self.assertEqual(self.review(5, fork_rev=4)['status'], 'source_target_settled')
        self.edit(5, 'accept', 'criteria')
        self.edit(6, 'accept', 'review')
        self.refuse(7, 'destination_target_settled')

    def test_racing_operators_record_one_reviewed_decision(self):
        args = ['adopt-date', 'choice', 'review', '--source-revision', 2, '--expect', 5, *self.operator]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.process(*args), range(2)))
        self.assertEqual(sorted(item.returncode for item in results), [0, 1])
        self.assertIn('stale revision', next(item.stdout for item in results if item.returncode))
        self.assertEqual(len(self.states()), 8)

    def test_verified_fork_origin_required(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE revisions SET detail=? WHERE scenario='choice' AND revision=1",
                         (json.dumps(dict(from_scenario='baseline', from_revision=4)),))
        before = self.db.read_bytes()
        self.assertIn('fork origin', self.review(5, ok=False)['reason'])
        self.adopt(5, ok=False)
        self.assertEqual(self.db.read_bytes(), before)
