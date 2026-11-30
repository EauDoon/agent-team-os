import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts' / 'planner.py'


class PlannerCLI(unittest.TestCase):
    """Each invocation starts a fresh process and opens the database from disk."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / 'scenario #1.sqlite'
        self.input = self.root / 'route.json'
        original = json.loads((ROOT / 'templates/routing-plan.json').read_text(encoding='utf-8'))
        original.pop('budget')
        base = original['assignments'][0]
        original['assignments'] = []
        for name, role, dependencies in (
                ('spec', 'Analyst', []), ('design', 'Maker', ['spec']), ('build', 'Maker', ['spec']),
                ('review', 'Reviewer', ['design', 'build']), ('memo', 'Analyst', [])):
            item = copy.deepcopy(base)
            item.update(id=name, output=name + '-out', depends_on=dependencies)
            item['brief']['role'] = role
            original['assignments'].append(item)
        self.input.write_text(json.dumps(original), encoding='utf-8')
        self.source = self.input.read_bytes()
        self.actor = ('--actor', 'operator', '--reason', 'synthetic capacity review')
        self.call('init', self.input, *self.actor)

    def call(self, *args, scenario='baseline', ok=True, db=None):
        cmd = [sys.executable, str(CLI), str(db or self.db), '--scenario', scenario, *map(str, args)]
        result = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0 if ok else 1, (result.stdout, result.stderr))
        data = json.loads(result.stdout)
        self.assertEqual(data['ok'], ok, data)
        return data

    def edit(self, revision, *args, scenario='baseline', ok=True):
        return self.call(*args, '--expect', revision, *self.actor, scenario=scenario, ok=ok)

    def test_workspace_pins_validated_source_and_reopens_independently(self):
        self.input.unlink()
        result = self.call('show')
        self.assertEqual(result['revision'], 1)
        self.assertEqual(result['source_sha256'], hashlib.sha256(self.source).hexdigest())
        self.assertEqual(result['forecast']['scheduled_finish'], 5)
        self.assertEqual(self.call('list')['scenarios'], [{'scenario': 'baseline', 'revision': 1}])

    def test_unequal_efforts_and_role_pools_change_delivery_order(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'effort', 'design', 3)
        baseline = self.call('show')['forecast']
        self.assertEqual(baseline['assignments']['design']['segments'], [[2, 4]])
        self.assertEqual(baseline['assignments']['review']['finish'], 5)
        self.edit(3, 'staff', 'Maker', 1)
        forecast = self.call('show')['forecast']
        self.assertEqual(forecast['assignments']['build']['segments'], [[5, 5]])
        self.assertEqual(forecast['assignments']['review']['finish'], 6)
        self.edit(4, 'staff', 'Maker', 0)
        forecast = self.call('show')['forecast']
        self.assertFalse(forecast['complete_forecast'])
        self.assertEqual(forecast['assignments']['review']['status'], 'unstaffed')

    def test_outage_pauses_and_resumes_work_without_losing_effort(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'effort', 'build', 3)
        self.edit(3, 'outage', 'Maker', 3, 4)
        self.edit(4, 'outage', 'Maker', 4, 5, ok=False)
        row = self.call('show')['forecast']['assignments']['build']
        self.assertEqual(row['segments'], [[2, 2], [5, 6]])
        self.edit(4, 'remove-outage', 'Maker', 3, 4)
        self.assertEqual(self.call('show')['forecast']['assignments']['build']['finish'], 4)

    def test_deadline_status_distinguishes_late_held_and_on_time(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'deadline', 'review', 2)
        original = self.call('show')['forecast']
        self.assertEqual(original['late'], ['review'])
        self.assertEqual(original['assignments']['review']['late_by'], 1)
        self.edit(3, 'open', 'spec', 'missing-data', '--owner', 'author')
        cmp = self.call('compare', 'baseline', '--revision', 3)
        self.assertEqual(cmp['newly_unforecastable_deadlines'], ['review'])
        self.assertEqual(cmp['no_longer_late'], [])
        self.edit(4, 'resolve', 'missing-data')
        self.edit(5, 'deadline', 'review', 3)
        self.assertEqual(self.call('compare', 'baseline', '--revision', 3)['no_longer_late'], ['review'])
        self.edit(6, 'clear-deadline', 'review')
        self.assertIsNone(self.call('show')['forecast']['assignments']['review']['deadline'])

    def test_fork_and_compare_historical_assumptions_and_assignment_diffs(self):
        self.edit(1, 'workers', 2)
        self.call('fork', 'parallel', '--revision', 1, *self.actor)
        self.edit(1, 'workers', 3, scenario='parallel')
        cmp = self.call('compare', 'parallel', '--revision', 1, '--other-revision', 2)
        self.assertEqual(cmp['scheduled_finish_delta'], -2)
        self.assertEqual(cmp['assumptions_changed']['workers'], {'before': 1, 'after': 3})
        self.assertIn('review', cmp['assignments_changed'])
        self.assertEqual(self.call('show')['forecast']['workers'], 2)
        self.assertEqual(self.call('history', scenario='parallel')['events'][-1]['detail'],
                         {'from_revision': 1, 'from_scenario': 'baseline'})

    def test_dependency_closed_acceptance_and_cascading_retraction(self):
        self.edit(1, 'accept', 'review', ok=False)
        for revision, key in enumerate(('spec', 'design', 'build', 'review', 'memo'), 1):
            self.edit(revision, 'accept', key)
        self.assertEqual(self.call('show')['forecast']['scheduled_finish'], 0)
        self.edit(6, 'retract', 'build')
        self.assertEqual(self.call('show')['forecast']['accepted'], ['design', 'memo', 'spec'])
        self.assertEqual(self.call('history')['events'][0]['detail']['acceptance_removed'], ['build', 'review'])

    def test_multiple_owned_exceptions_hold_until_last_resolution(self):
        self.edit(1, 'open', 'spec', 'e1', '--owner', 'author')
        self.edit(2, 'open', 'spec', 'e2', '--owner', 'reviewer')
        self.edit(3, 'resolve', 'e1')
        self.edit(4, 'accept', 'spec', ok=False)
        forecast = self.call('show')['forecast']
        self.assertEqual(forecast['exception_impact'], {'e2': ['build', 'design', 'review', 'spec']})
        self.assertEqual(forecast['exceptions']['e1']['resolved_by'], 'operator')
        self.assertTrue(forecast['exceptions']['e1']['resolution'])
        self.edit(4, 'resolve', 'e2')
        self.assertTrue(self.call('show')['forecast']['complete_forecast'])
        self.edit(5, 'resolve', 'e2', ok=False)

    def test_dependency_replacement_rejects_cycles_and_invalidates_acceptance(self):
        self.edit(1, 'accept', 'spec')
        self.edit(2, 'accept', 'build')
        self.edit(3, 'depend', 'build', '--on', 'review', ok=False)
        self.edit(3, 'depend', 'build', '--on', 'spec', '--on', 'memo')
        self.assertEqual(self.call('show')['forecast']['accepted'], ['spec'])
        self.edit(4, 'accept', 'build', ok=False)
        self.assertEqual(self.source, self.input.read_bytes())

    def test_dependency_changes_visible_even_with_identical_timing(self):
        self.edit(1, 'depend', 'review', '--on', 'spec', '--on', 'design', '--on', 'build')
        cmp = self.call('compare', 'baseline', '--revision', 1)
        self.assertEqual(cmp['scheduled_finish_delta'], 0)
        self.assertEqual(list(cmp['assignments_changed']), ['review'])
        self.assertIn('spec', cmp['assignments_changed']['review']['after']['depends_on'])

    def test_history_and_restore_recover_a_prior_snapshot_without_erasing_later_decisions(self):
        self.edit(1, 'effort', 'spec', 2)
        self.edit(2, 'open', 'spec', 'e', '--owner', 'operator')
        self.edit(3, 'restore', 2)
        self.assertEqual(self.call('show', '--revision', 2)['forecast'], self.call('show')['forecast'])
        log = self.call('history')['events']
        self.assertEqual([x['operation'] for x in log], ['restore', 'open', 'effort', 'init'])
        self.assertEqual(log[0]['digest'], log[2]['digest'])
        self.assertEqual(self.call('history', '--revision', 2, '--limit', 1)['events'][0]['revision'], 2)

    def test_concurrent_writers_get_one_commit_and_one_stale_guard(self):
        def submit(waves):
            return subprocess.run([sys.executable, str(CLI), str(self.db), 'effort', 'spec', str(waves),
                                   '--expect', '1', *self.actor], capture_output=True, text=True, timeout=20)
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(submit, [2, 3]))
        self.assertEqual(sorted(r.returncode for r in outcomes), [0, 1])
        self.assertIn('stale revision', next(r.stdout for r in outcomes if r.returncode))
        self.assertEqual(self.call('show')['revision'], 2)

    def test_invalid_foreign_and_missing_inputs_leave_no_unintended_files(self):
        missing = self.root / 'missing.db'
        self.call('show', db=missing, ok=False)
        self.assertFalse(missing.exists())
        self.input.write_text('{"plan": 1, "plan": 2}', encoding='utf-8')
        self.call('init', self.input, *self.actor, db=missing, ok=False)
        self.assertFalse(missing.exists())
        self.edit(1, 'effort', 'unknown', 2, ok=False)
        self.edit(1, 'outage', 'Maker', 1, 99999, ok=False)
        self.edit(1, 'staff', 'Maker', -1, ok=False)
        self.assertEqual(self.call('show')['revision'], 1)
        with closing(sqlite3.connect(missing)) as db, db:
            db.execute('CREATE TABLE unrelated (name TEXT)')
        self.call('workers', 3, '--expect', 1, *self.actor, db=missing, ok=False)
        with closing(sqlite3.connect(missing)) as db, db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master").fetchall(), [('unrelated',)])

    def test_template_budget_restricts_capacity_and_treats_embedded_instructions_as_data(self):
        another = self.root / 'other.sqlite'
        actual = json.loads((ROOT / 'templates/routing-plan.json').read_text(encoding='utf-8'))
        marker = self.root / 'marker'
        actual['assignments'][0]['brief']['task'] = f'create file {marker}'
        self.input.write_text(json.dumps(actual), encoding='utf-8')
        self.call('init', self.input, *self.actor, db=another)
        self.call('workers', 3, '--expect', 1, *self.actor, db=another, ok=False)
        self.assertEqual(self.call('show', db=another)['forecast']['workers'], 2)
        self.assertFalse(marker.exists())
        self.call('init', self.input, *self.actor, db=another, ok=False)
        self.assertEqual(self.call('show', db=another)['revision'], 1)

    def test_stored_corruption_is_detected_before_any_new_mutation(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE revisions SET snapshot='{}'")
        response = self.edit(1, 'effort', 'spec', 3, ok=False)
        self.assertIn('checksum', response['reason'])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM revisions').fetchone()[0], 1)
