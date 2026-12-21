"""Pinned planning history and an independent enumeration of possible finish waves."""
import json
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.commitment_outcomes import outcome

ROOT = Path(__file__).resolve().parents[1]


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / 'review.sqlite'
        guide = (ROOT / 'docs/date-adoption.md').read_text(encoding='utf-8')
        for line in guide.splitlines():
            if not line.startswith('python3 scripts/'):
                continue
            args = shlex.split(line)[3:]
            if args[0] == 'init':
                args[1] = ROOT / args[1]
            self.call(*args)
            if args[0] == 'adopt-date':
                break

    def call(self, *args, ok=True):
        p = subprocess.run([sys.executable, ROOT / 'scripts/planner.py', self.db, *map(str, args)],
                           cwd=self.work, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0 if ok else 1, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def edit(self, rev, *args):
        return self.call(*args, '--expect', rev, '--actor', 'lead', '--reason', 'synthetic evidence')

    def report(self, rev, wave, *rows, amend=False):
        path = self.work / 'work.json'
        path.write_text(json.dumps(dict(through_wave=wave, assignments=list(rows))), encoding='utf-8')
        return self.edit(rev, 'amend' if amend else 'observe', path)

    def view(self, evidence, anchor=7, ok=True):
        before = self.db.read_bytes()
        result = self.call('commitment-outcomes', '--commitment-revision', anchor, '--revision', evidence, ok=ok)
        self.assertEqual(self.db.read_bytes(), before)
        return result

    def test_require_met_checks_only_selected_original_commitments(self):
        args = ('commitment-outcomes', '--commitment-revision', 7, '--revision')
        self.assertEqual(self.call(*args, 7, '--require-met', 'approval', ok=False)['unmet_commitments'],
                         ['approval'])
        self.edit(7, 'deadline', 'review', 6)
        self.edit(8, 'clear-deadline', 'build')
        self.edit(9, 'accept', 'criteria')
        self.edit(10, 'observe', ROOT / 'examples/commitment-progress.json')
        before = self.db.read_bytes()
        checked = self.call(*args, 11, '--require-met', 'review', '--require-met', 'build', ok=False)
        self.assertEqual(checked['unmet_commitments'], ['review'])
        self.assertEqual(checked['assignments']['review']['late_by_min'], 1)
        self.assertEqual(self.call(*args, 11, '--require-met', 'build')['unmet_commitments'], [])
        self.call(*args, 11, '--require-met', 'criteria', ok=False)
        self.call(*args, 11, '--require-met', 'build', '--require-met', 'build', ok=False)
        self.assertEqual(self.db.read_bytes(), before)

    def test_guide_actuals_corrections_and_clean_restore(self):
        self.edit(7, 'deadline', 'review', 6)
        self.edit(8, 'clear-deadline', 'build')
        self.edit(9, 'accept', 'criteria')
        self.edit(10, 'observe', ROOT / 'examples/commitment-progress.json')
        first = self.view(11)
        self.assertEqual(first['counts'], dict(met=2, missed=1, indeterminate=0))
        review = first['assignments']['review']
        self.assertEqual((review['committed_due'], review['current_due'], review['late_by_min']), (3, 6, 1))
        self.assertIsNone(first['assignments']['build']['current_due'])
        self.edit(11, 'amend', ROOT / 'examples/commitment-correction.json')
        amended = self.view(12)['assignments']['review']
        self.assertEqual((amended['verdict'], amended['late_by_min'], amended['late_by_max']),
                         ('indeterminate', 0, 2))
        self.assertEqual(self.view(11), first)
        self.edit(12, 'restore', 11)
        self.assertEqual(self.view(13)['assignments'], first['assignments'])
        self.view(11, anchor=12, ok=False)
        self.view(2**64, ok=False)

    def test_compare_corrected_verdicts_with_unchanged_totals_and_restores(self):
        def compare(start, end, ok=True):
            snapshot = self.db.read_bytes()
            result = self.call('commitment-outcomes', '--commitment-revision', 7,
                               '--revision', end, '--since-revision', start, ok=ok)
            self.assertEqual(self.db.read_bytes(), snapshot)
            return result

        def record(revision, approval, build):
            self.report(revision, 8, dict(id='approval', spent=1, remaining=0, completed_wave=approval),
                        dict(id='build', spent=1, remaining=0, completed_wave=build), amend=revision != 7)

        record(7, 1, 7)
        before = self.view(8)
        self.edit(8, 'clear-deadline', 'approval')
        dates = compare(8, 9)['comparison']
        self.assertEqual(dates['current_due_changed'], ['approval'])
        self.assertEqual(dates['newly_missed'], [])
        record(9, 3, 5)
        result = compare(8, 10)
        changes = result.pop('comparison')
        self.assertEqual(result, self.view(10))
        self.assertEqual(changes['from_counts'], result['counts'])
        self.assertEqual(changes['newly_met'], ['build'])
        self.assertEqual(changes['newly_missed'], ['approval'])
        self.assertEqual(changes['previous'], {key: before['assignments'][key] for key in ('approval', 'build')})
        record(10, 4, 5)
        delay = compare(10, 11)['comparison']
        self.assertEqual(delay['newly_missed'], [])
        self.assertEqual(delay['delay_bounds_changed'], ['approval'])
        self.edit(11, 'restore', 6)
        self.assertEqual(compare(11, 12)['comparison']['now_indeterminate'], ['approval', 'build'])
        self.assertFalse(compare(10, 10)['comparison']['previous'])
        compare(11, 10, ok=False)
        compare(6, 10, ok=False)

    def test_task_specific_elapsed_evidence_and_cohort(self):
        self.report(7, 8)
        self.edit(8, 'accept', 'approval')
        self.edit(9, 'deadline', 'criteria', 9)
        result = self.view(10)
        self.assertEqual(result['counts']['indeterminate'], 3)
        self.assertEqual(result['assignments']['approval']['accepted_wave'], 8)
        self.assertNotIn('criteria', result['assignments'])
        self.report(10, 9, dict(id='build', spent=1, remaining=1))
        build = self.view(11)['assignments']['build']
        self.assertEqual((build['verdict'], build['late_by_min'], build['late_by_max']), ('missed', 5, None))
        self.assertNotIn('approval', self.view(11, anchor=10)['assignments'])

    def test_reopened_output_propagates_and_amended_report_can_remove_break(self):
        self.report(7, 2, dict(id='approval', spent=1, remaining=0, completed_wave=1))
        self.report(8, 4, dict(id='approval', spent=2, remaining=1))
        row = self.view(9)['assignments']['approval']
        self.assertEqual((row['verdict'], row['event']['revision']), ('indeterminate', 9))
        self.report(9, 4, dict(id='approval', spent=1, remaining=0, completed_wave=2), amend=True)
        row = self.view(10)['assignments']['approval']
        self.assertEqual((row['basis'], row['late_by_min']), ('exact_completion', 1))
        self.edit(10, 'restore', 8)
        self.assertEqual(self.view(11)['assignments']['approval']['verdict'], 'met')
        self.report(11, 5, dict(id='approval', spent=2, remaining=0, completed_wave=5))
        self.assertEqual(self.view(12)['assignments']['approval']['basis'], 'scope_or_output_reopened')

    def test_retraction_and_dependency_scope_follow_effective_lineage(self):
        self.edit(7, 'accept', 'criteria')
        self.edit(8, 'retract', 'criteria')
        review = self.view(9)['assignments']['review']
        self.assertEqual((review['basis'], review['event']['assignment']), ('scope_or_output_reopened', 'criteria'))
        self.edit(9, 'restore', 8)
        self.assertEqual(self.view(10)['assignments']['review']['basis'], 'no_work_report')
        self.edit(10, 'depend', 'criteria', '--on', 'build')
        self.assertEqual(self.view(11)['assignments']['review']['event']['revision'], 11)
        self.assertEqual(self.view(11)['assignments']['approval']['basis'], 'no_work_report')
        self.edit(11, 'restore', 6)
        self.assertEqual({r['basis'] for r in self.view(12)['assignments'].values()}, {'commitment_restored_away'})

    def test_inconsistent_restore_provenance_and_gap_fail_closed(self):
        self.edit(7, 'restore', 6)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE revisions SET detail=? WHERE revision=8 AND scenario='baseline'",
                       (json.dumps(dict(from_revision=7)),))
        self.view(8, ok=False)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM revisions WHERE revision=5 AND scenario='baseline'")
        self.view(7, anchor=4, ok=False)


class EvidenceIntervalTests(unittest.TestCase):
    def test_every_interval_against_enumerated_finishes(self):
        for due in range(1, 13):
            for start in range(1, 13):
                for end in range(start, 13):
                    delays = [max(0, wave - due) for wave in range(start, end + 1)]
                    expected = 'met' if not any(delays) else 'missed' if all(delays) else 'indeterminate'
                    report = dict(remaining=0, needs_recheck=False, completed_wave=None,
                                  earliest_completion=start, completed_by_wave=end)
                    result = outcome(due, report)
                    self.assertEqual((result['verdict'], result['late_by_min'], result['late_by_max']),
                                     (expected, min(delays), max(delays)))
