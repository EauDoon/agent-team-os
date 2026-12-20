"""Check the actual role handover CLI and detached reviewer against stored snapshots."""
import hashlib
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
PLANNER = ROOT / 'scripts/planner.py'
REVIEWER = ROOT / 'scripts/review_handoff.py'
ACTOR = ('--actor', 'operator', '--reason', 'synthetic coverage')


class TransferCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.original = Path(folder.name) / 'old.sqlite'
        setup = [('init', ROOT / 'examples/deadline-extension-plan.json'),
                 ('deadline', 'build', 2, '--expect', 1), ('outage', 'Maker', 2, 2, '--expect', 2),
                 ('outage', 'Analyst', 1, 1, '--expect', 3),
                 ('observe', ROOT / 'examples/transfer-opening.json', '--expect', 4)]
        for args in setup:
            subprocess.run([sys.executable, PLANNER, cls.original, *map(str, args), *ACTOR], check=True,
                           capture_output=True, timeout=45)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / 'role.sqlite'
        with closing(sqlite3.connect(self.original)) as old, closing(sqlite3.connect(self.db)) as new:
            old.backup(new)

    def process(self, *args):
        return subprocess.run([sys.executable, PLANNER, self.db, *map(str, args)], cwd=self.work, text=True,
                              capture_output=True, timeout=45)

    def call(self, *args, ok=True):
        p = self.process(*args)
        self.assertEqual(p.returncode, 0 if ok else 1, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def edit(self, head, *args):
        return self.call(*args, '--expect', head, *ACTOR)

    def transfer(self, head):
        return self.edit(head, 'transfer-role', 'build', '--to', 'Analyst')

    def state(self, rev):
        with closing(sqlite3.connect(self.db)) as db:
            return json.loads(db.execute("SELECT snapshot FROM revisions WHERE revision=? AND scenario='baseline'",
                                         (rev,)).fetchone()[0])

    def version(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute('PRAGMA user_version').fetchone()[0]

    def note(self, name, wave, rows):
        path = self.work / name
        path.write_text(json.dumps(dict(through_wave=wave, assignments=rows)), encoding='utf-8')
        return path

    def test_compare_all_transfer_options_at_one_revision(self):
        self.edit(5, 'staff', 'Reviewer', 0)
        self.edit(6, 'open', 'build', 'hold', '--owner', 'planner')
        original = self.db.read_bytes()
        report = self.call('transfer-options', 'build', '--revision', 6)
        self.assertEqual((report['outgoing_role'], report['current_finish'], report['deadline']), ('Maker', 3, 2))
        analyst, other, blocked = report['options']
        self.assertEqual([item['incoming_role'] for item in report['options']], ['Analyst', 'Coordinator', 'Reviewer'])
        self.assertEqual((analyst['status'], analyst['finish'], analyst['late_by']), ('ready', 2, 0))
        self.assertIn('build', analyst['no_longer_late'])
        self.assertFalse(other['complete_forecast'])
        self.assertEqual((blocked['status'], blocked['finish']), ('incoming_role_unstaffed', None))
        held = self.call('transfer-options', 'build', '--revision', 7)
        self.assertEqual({item['status'] for item in held['options']}, {'operator_gate'})
        self.call('transfer-options', 'absent', '--revision', 5, ok=False)
        self.assertEqual(original, self.db.read_bytes())

    def test_owner_impact_includes_inherited_holds_and_omits_resolved_keys(self):
        self.edit(5, 'open', 'criteria', 'part', '--owner', 'ops')
        self.edit(6, 'open', 'review', 'signoff', '--owner', 'legal')
        self.edit(7, 'resolve', 'part')
        original = self.db.read_bytes()
        report = self.call('owner-impact', '--revision', 7)
        self.assertEqual(report['joint_tasks'], {'review': ['legal', 'ops']})
        legal, ops = report['owners']
        self.assertEqual(legal['remaining_holds'], {'part': ['review']})
        self.assertEqual(legal['newly_scheduled'], [])
        self.assertEqual(ops['newly_scheduled'], ['criteria'])
        after = self.call('owner-impact', '--revision', 8)
        self.assertEqual(after['joint_tasks'], {})
        self.assertEqual([item['owner'] for item in after['owners']], ['legal'])
        self.assertEqual(self.db.read_bytes(), original)

    def test_only_role_changes_and_two_distinct_work_windows(self):
        contents = self.db.read_bytes()
        preview = self.call('review-transfer', 'build', '--to', 'Analyst', '--revision', 5)
        self.assertEqual(preview['status'], 'ready')
        build = preview['forecast_change']['assignments_changed']['build']
        self.assertEqual((build['before']['finish'], build['after']['finish']), (3, 2))
        self.call('transfer-role', 'build', '--to', 'Analyst', '--expect', 4, *ACTOR, ok=False)
        self.assertEqual(contents, self.db.read_bytes())
        self.transfer(5)
        self.assertEqual(self.version(), 4)
        original, actual = self.state(5), self.state(6)
        self.assertEqual(actual.pop('role_catalog'), ['Analyst', 'Coordinator', 'Maker', 'Reviewer'])
        next(r for r in original['plan']['assignments'] if r['id'] == 'build')['brief']['role'] = 'Analyst'
        self.assertEqual(actual, original)
        event = self.call('history', '--limit', 1)['events'][0]
        self.assertEqual(event['detail']['observation_sha256'], preview['observation_sha256'])
        changes = json.dumps(preview['forecast_change'], sort_keys=True, separators=(',', ':')).encode()
        self.assertEqual(event['detail']['forecast_change_sha256'], hashlib.sha256(changes).hexdigest())
        self.assertEqual(self.call('deadline-check', '--revision', 5)['baseline']['status'], 'infeasible')
        self.assertEqual(self.call('deadline-check', '--revision', 6)['baseline']['status'], 'feasible')
        self.call('deadline-check', '--revision', 6, '--role-slot', 'Maker')
        self.edit(6, 'observe', ROOT / 'examples/transfer-completion.json')
        study = self.call('effort-reconciliation', '--revision', 7, '--calendar-revision', 4)
        units = [(r['role'], r['effort'], r['placement']) for r in study['increments']]
        self.assertEqual(units, [('Maker', 1, [[1, 1]]), ('Analyst', 1, [[2, 2]])])
        self.edit(7, 'restore', 5)
        self.assertEqual(self.state(8), self.state(5))
        self.assertEqual(self.version(), 4)
        self.assertEqual(study, self.call('effort-reconciliation', '--revision', 7, '--calendar-revision', 4))

    def test_unavailable_stale_held_or_settled_work_fails_without_writes(self):
        def denied(head, status):
            before = self.db.read_bytes()
            preview = self.call('review-transfer', 'build', '--to', 'Analyst')
            self.assertEqual(preview['status'], status)
            self.call('transfer-role', 'build', '--to', 'Analyst', '--expect', head, *ACTOR, ok=False)
            self.assertEqual(before, self.db.read_bytes())
        self.edit(5, 'staff', 'Analyst', 0)
        denied(6, 'incoming_role_unstaffed')
        self.edit(6, 'restore', 5)
        self.edit(7, 'open', 'build', 'waiting', '--owner', 'reviewer')
        denied(8, 'operator_gate')
        self.edit(8, 'resolve', 'waiting')
        self.edit(9, 'observe', self.note('clock.json', 2, []))
        denied(10, 'current_progress_required')
        self.edit(10, 'observe', ROOT / 'examples/transfer-completion.json')
        denied(11, 'settled')
        self.assertEqual(self.version(), 2)

    def test_boundary_correction_charges_pre_transfer_role(self):
        self.transfer(5)
        self.edit(6, 'amend', self.note('correct.json', 1, [dict(id='build', spent=0, remaining=2)]))
        self.edit(7, 'observe', self.note('later.json', 3, [dict(id='build', spent=2, remaining=0,
                                                               completed_wave=3)]))
        rows = self.call('effort-reconciliation', '--revision', 8, '--calendar-revision', 4)['increments']
        self.assertEqual([(r['role'], r['first'], r['effort']) for r in rows], [('Analyst', 2, 2)])
        pinned = self.call('effort-reconciliation', '--revision', 6, '--calendar-revision', 4)
        self.assertEqual(pinned['increments'][0]['role'], 'Maker')

    def test_format_three_collective_case_preserves_historical_shortfall(self):
        self.edit(5, 'observe', self.note('overlap.json', 1, [dict(id='approval', spent=1, remaining=1)]))
        opening = self.call('effort-case', 'open', 'overlap', '--evidence-revision', 6, '--calendar-revision', 1,
                            '--owner', 'lead', '--expect', 6, *ACTOR)['event']
        self.assertEqual((self.version(), opening['proof']['shortfall']), (3, 1))
        self.transfer(6)
        current = self.call('effort-case', 'review', 'overlap')
        self.assertFalse(current['eligible_evidence'])
        build = next(r for r in current['study']['increments'] if r['assignment'] == 'build')
        self.assertEqual((build['role'], build['effort']), ('Maker', 1))
        self.edit(7, 'amend', self.note('balance.json', 1, [dict(id='build', spent=0, remaining=2)]))
        ending = self.call('effort-case', 'close', 'overlap', '--expect', 8, *ACTOR)['event']
        self.assertEqual(ending['disposition'], 'verified_fit')
        self.assertEqual(self.call('effort-case', 'show', 'overlap')['case']['opening'], opening)
        self.assertEqual(self.version(), 4)

    def test_transfer_eligibility_is_distinct_from_calendar_feasibility(self):
        self.edit(5, 'outage', 'Analyst', 2, 2)
        preview = self.call('review-transfer', 'build', '--to', 'Analyst')
        self.assertEqual(preview['forecast_change']['assignments_changed']['build']['after']['finish'], 3)
        self.transfer(6)
        self.assertEqual(self.call('deadline-check')['baseline']['status'], 'infeasible')
        self.edit(7, 'observe', ROOT / 'examples/transfer-completion.json')
        report = self.call('effort-reconciliation', '--revision', 8, '--calendar-revision', 6)
        self.assertEqual((report['required'], report['maximum_placeable'], report['shortfall']), (2, 1, 1))

    def test_one_winner_and_fork_isolation(self):
        self.call('fork', 'control', '--revision', 5, *ACTOR)
        args = ('transfer-role', 'build', '--to', 'Analyst', '--expect', 5, *ACTOR)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.process(*args), range(2)))
        self.assertEqual(sorted(p.returncode for p in results), [0, 1])
        untouched = self.call('--scenario', 'control', 'show')['forecast']['assignments']['build']
        self.assertEqual((untouched['role'], untouched['finish']), ('Maker', 3))

    def test_v1_v2_export_stable_aliases_restore_and_adjacent_validation(self):
        def export(name, lo, hi, version):
            path = self.work / name
            receipt = self.call('handoff', '--from-revision', lo, '--revision', hi, '--output', path)
            data = json.loads(path.read_bytes())
            self.assertEqual(data['format'], 'agent-team-planning-handoff/' + version)
            return path, receipt['sha256'], data
        def read(path, sha, *args, ok=True):
            p = subprocess.run([sys.executable, REVIEWER, path, '--sha256', sha, *map(str, args)], cwd=self.work,
                               text=True, capture_output=True, timeout=45)
            self.assertEqual(p.returncode, 0 if ok else 1, p.stdout + p.stderr)
            return json.loads(p.stdout)
        old, checksum, _ = export('old.json', 4, 5, 'v1')
        self.transfer(5)
        self.edit(6, 'restore', 5)
        current, digest, document = export('portable.json', 5, 7, 'v2')
        self.assertEqual(read(old, checksum)['timeline'][-1]['revision'], 5)
        diff = read(current, digest, '--compare', 5, 6)
        self.assertEqual([r['inputs']['role'] for r in diff['tasks'] if 'role' in r['inputs']],
                         [dict(before=3, after=1)])
        role = read(current, digest, '--role', 3)['timeline']
        self.assertEqual([len(row['tasks']) for row in role], [1, 0, 1])
        self.assertEqual(role[1]['scheduled_worker_waves'], 0)
        self.assertEqual(role[0]['scheduled_worker_waves'], role[2]['scheduled_worker_waves'])
        preview = read(current, digest, '--preview-staffing', 2, '--staff', 3, 0)['timeline']
        self.assertEqual([row['vacant_roles'] for row in preview], [[], [3], []])
        self.assertEqual([row['after_complete'] for row in preview], [False, True, False])
        middle = document['frames'][1]['inputs']['roles']
        self.assertEqual(middle[2], dict(cap=None, outages=[]))
        middle[1]['cap'] = 7
        raw = json.dumps(document).encode()
        altered = self.work / 'inconsistent.json'
        altered.write_bytes(raw)
        read(altered, hashlib.sha256(raw).hexdigest(), ok=False)
