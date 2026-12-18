"""Black-box checkpoint histories and an independent per-wave placement oracle."""
import itertools
import json
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.effort_reconciliation import reconcile

ROOT = Path(__file__).resolve().parents[1]


class ReconciliationCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / 'reports.sqlite'
        self.actor = ['--actor', 'lead', '--reason', 'synthetic report']
        self.call('init', ROOT / 'examples/deadline-extension-plan.json', *self.actor)

    def call(self, *args, scenario='baseline', ok=True):
        p = subprocess.run([sys.executable, ROOT / 'scripts/planner.py', self.db, '--scenario',
                            scenario, *map(str, args)], cwd=self.work, text=True,
                           capture_output=True, timeout=45)
        self.assertEqual(p.returncode, 0 if ok else 1, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def edit(self, rev, *args, scenario='baseline'):
        return self.call(*args, '--expect', rev, *self.actor, scenario=scenario)

    def record(self, rev, through, rows, scenario='baseline', amend=False):
        path = self.work / 'work.json'
        path.write_text(json.dumps(dict(through_wave=through, assignments=rows)), encoding='utf-8')
        self.edit(rev, 'amend' if amend else 'observe', path, scenario=scenario)

    def check(self, evidence, calendar, scenario='baseline', ok=True):
        original = self.db.read_bytes()
        report = self.call('effort-reconciliation', '--revision', evidence, '--calendar-revision',
                           calendar, scenario=scenario, ok=ok)
        self.assertEqual(self.db.read_bytes(), original)
        return report

    def test_pinned_calendar_role_outage_and_inherited_amendment(self):
        original = [dict(id=task, spent=1, remaining=1) for task in ('approval', 'build')]
        self.record(1, 1, original)
        self.edit(2, 'workers', 2)
        self.edit(3, 'outage', 'Maker', 1, 1)
        for cal, maximum in [(1, 1), (3, 2), (4, 1)]:
            report = self.check(2, cal)
            self.assertEqual(report['maximum_placeable'], maximum)
            if maximum == 1:
                self.assertEqual(sum(edge['capacity'] for edge in report['minimum_cut']), maximum)
        self.call('fork', 'first', '--revision', 4, *self.actor)
        self.call('fork', 'second', '--revision', 1, *self.actor, scenario='first')
        self.record(1, 1, [dict(id='build', spent=0, remaining=1)], 'second', amend=True)
        fixed = self.check(2, 1, 'second')
        self.assertEqual((fixed['status'], fixed['required']), ('fits', 1))
        self.assertEqual(fixed['increments'][0]['source_scenario'], 'baseline')
        self.record(2, 1, [dict(id='build', spent=1, remaining=2)], 'second', amend=True)
        revised = self.check(3, 1, 'second')
        build = next(r for r in revised['increments'] if r['assignment'] == 'build')
        self.assertEqual((build['source_scenario'], build['report_revision']), ('baseline', 2))
        self.assertEqual(build['effective_report'], {'scenario': 'second', 'revision': 3})
        self.edit(3, 'restore', 1, scenario='second')
        self.assertEqual(self.check(4, 1, 'second')['status'], 'shortfall')
        self.assertEqual(self.check(1, 1)['status'], 'no_reported_effort')
        self.check(2**64, 1, ok=False)

    def test_restatement_moves_the_same_finish_but_does_not_relax_an_earlier_checkpoint(self):
        self.edit(1, 'outage', 'Maker', 1, 2)
        done = dict(id='build', spent=1, remaining=0)
        self.record(2, 4, [dict(done, completed_wave=1)])
        self.record(3, 5, [done])
        self.record(4, 6, [done])
        self.assertEqual(self.check(5, 2)['status'], 'shortfall')
        self.record(5, 6, [dict(done, completed_wave=3)], amend=True)
        result = self.check(6, 2)
        self.assertEqual(result['status'], 'fits')
        row, = result['increments']
        self.assertEqual((row['last'], row['upper_bound_source']['revision']), (3, 6))
        self.record(6, 6, [dict(done, completed_wave=2)], amend=True)
        self.assertEqual(self.check(7, 2)['status'], 'shortfall')
        self.record(7, 8, [dict(done, spent=2, completed_wave=8)])
        self.assertEqual(self.check(8, 2)['status'], 'shortfall')
        self.edit(8, 'restore', 6)
        self.assertEqual(self.check(9, 2)['increments'], result['increments'])
        self.assertEqual(self.check(5, 2)['status'], 'shortfall')

    def test_old_case_replays_its_original_receipt_then_uses_corrected_finish(self):
        from unittest.mock import patch
        from scripts import planner

        self.edit(1, 'outage', 'Maker', 1, 2)
        done = dict(id='build', spent=1, remaining=0)
        self.record(2, 4, [dict(done, completed_wave=1)])
        self.record(3, 5, [done])
        self.record(4, 5, [dict(done, completed_wave=3)], amend=True)
        # Create the case with the former upper-bound calculation only.
        command = planner.parser().parse_args([str(self.db), 'effort-case', 'open', 'early',
                                               '--owner', 'lead', '--expect', '5', '--evidence-revision', '5',
                                               '--calendar-revision', '2', *self.actor])
        current = planner.report_increments
        with patch.object(planner, 'report_increments',
                          side_effect=lambda *args, **kw: current(*args, legacy_bounds=True)):
            entry = planner.run(command)['event']
        self.assertEqual(entry['proof']['shortfall'], 1)
        self.assertTrue(self.call('effort-case', 'review', 'early')['eligible_evidence'])
        self.edit(5, 'effort-case', 'close', 'early')
        self.assertEqual(self.call('effort-case', 'show', 'early')['case']['opening'], entry)

    def test_burst_loses_capacity_even_with_enough_total_calendar(self):
        rows = [dict(id=key, spent=0, remaining=4) for key in ('approval', 'build')]
        self.record(1, 1, rows)
        self.record(2, 3, [{**r, 'spent': 2} for r in rows])
        self.record(3, 5, [])
        result = self.check(4, 1)
        self.assertEqual((result['required'], result['maximum_placeable']), (4, 2))
        self.assertEqual({(r['first'], r['last']) for r in result['increments']}, {(2, 3)})

    def test_prerequisite_floor_finish_restatement_and_sparse_horizon(self):
        self.record(1, 2, [])
        self.edit(2, 'accept', 'criteria')
        self.record(3, 1000000000000, [dict(id='review', spent=1, remaining=0)])
        self.record(4, 1000000000001, [dict(id='review', spent=1, remaining=0, completed_wave=3)])
        self.edit(5, 'outage', 'Reviewer', 3, 3)
        broad = self.check(4, 6)
        self.assertEqual(broad['status'], 'fits')
        narrow = self.check(5, 6)
        self.assertEqual((narrow['status'], narrow['required'], narrow['maximum_placeable']), ('shortfall', 1, 0))
        self.assertEqual(narrow['increments'][0]['upper_bound_source'], {'scenario': 'baseline', 'revision': 5})
        self.assertEqual((narrow['increments'][0]['first'], narrow['increments'][0]['last']), (3, 3))

    def test_scope_limit_uses_effective_positive_increments(self):
        from scripts import planner
        command = planner.parser()
        path = self.work / 'many.json'
        for wave in range(1, 66):
            keys = ['build', 'approval'] if wave < 65 else ['build']
            path.write_text(json.dumps(dict(through_wave=wave, assignments=[
                dict(id=k, spent=wave, remaining=1) for k in keys])), encoding='utf-8')
            planner.run(command.parse_args([str(self.db), 'observe', str(path), '--expect', str(wave),
                                           *self.actor]))
        full = self.check(65, 1)
        self.assertEqual((len(full['increments']), full['required'], full['maximum_placeable']), (128, 128, 64))
        limited = self.check(66, 1)
        self.assertEqual(limited['status'], 'scope_limit')
        self.assertNotIn('maximum_placeable', limited)
        self.edit(66, 'restore', 65)
        self.assertEqual(self.check(67, 1)['increments'], full['increments'])

    def test_omitted_checkpoint_row_cannot_hide_a_shortfall(self):
        self.record(1, 1, [dict(id=k, spent=1, remaining=2) for k in ('approval', 'build')])
        with closing(sqlite3.connect(self.db)) as db, db:
            detail = json.loads(db.execute('SELECT detail FROM revisions WHERE revision=2').fetchone()[0])
            detail['assignments'].pop()
            db.execute('UPDATE revisions SET detail=? WHERE revision=2', (json.dumps(detail),))
        self.check(2, 1, ok=False)

    def test_bad_restore_and_missing_effective_revision_are_refused(self):
        self.record(1, 1, [dict(id='build', spent=1, remaining=2)])
        self.edit(2, 'restore', 1)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE revisions SET detail=? WHERE revision=3", (json.dumps(dict(from_revision=2)),))
        self.check(3, 1, ok=False)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM revisions WHERE revision=1")
        self.check(2, 2, ok=False)


class ExactPlacement(unittest.TestCase):
    def test_compressed_flow_matches_discrete_occupancy(self):
        rng = random.Random(20261201)
        for _ in range(100):
            horizon = rng.randint(1, 5)
            workers = rng.randint(1, 3)
            caps = {role: rng.randint(0, 3) for role in 'AB'}
            outage = rng.randint(1, horizon)
            calendar = dict(workers=workers, role_caps=caps, outages={'A': [[outage, outage]]})
            rows = []
            for i in range(rng.randint(1, 4)):
                first = rng.randint(1, horizon)
                last = rng.randint(first, horizon)
                rows.append(dict(assignment=str(i), role=rng.choice('AB'), first=first, last=last,
                                 effort=rng.randint(1, last - first + 1)))
            result = reconcile(calendar, rows)
            states = {(0,) * len(rows)}
            for wave in range(1, horizon + 1):
                valid = [i for i, row in enumerate(rows) if row['first'] <= wave <= row['last']
                         and (row['role'] != 'A' or wave != outage)]
                later = set(states)
                for count in range(1, min(len(valid), workers) + 1):
                    for chosen in itertools.combinations(valid, count):
                        if any(sum(rows[i]['role'] == role for i in chosen) > caps[role] for role in caps):
                            continue
                        for state in states:
                            if all(state[i] < rows[i]['effort'] for i in chosen):
                                later.add(tuple(n + (i in chosen) for i, n in enumerate(state)))
                states = later
            maximum = max(map(sum, states))
            self.assertEqual(result['maximum_placeable'], maximum)
            occupancy = {wave: [] for wave in range(1, horizon + 1)}
            for row in result['increments']:
                waves = [w for a, b in row['placement'] for w in range(a, b + 1)]
                self.assertLessEqual(len(waves), row['effort'])
                self.assertEqual(len(waves), len(set(waves)))
                for w in waves:
                    self.assertTrue(row['first'] <= w <= row['last'])
                    occupancy[w].append(row['role'])
            self.assertEqual(sum(map(len, occupancy.values())), maximum)
            for wave, roles in occupancy.items():
                self.assertLessEqual(len(roles), workers)
                for role in caps:
                    cap = 0 if role == 'A' and wave == outage else caps[role]
                    self.assertLessEqual(roles.count(role), cap)
            if result['shortfall']:
                self.assertEqual(sum(e['capacity'] for e in result['minimum_cut']), maximum)
