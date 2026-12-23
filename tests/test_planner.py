import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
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

    def test_signoff_discovery_lists_completed_work_and_individual_impact(self):
        self.observe(1, 2, [{'id': 'spec', 'spent': 1, 'remaining': 0},
                            {'id': 'memo', 'spent': 1, 'remaining': 1}])
        self.edit(2, 'open', 'spec', 'waiting', '--owner', 'ops')
        original = self.db.read_bytes()
        args = ('acceptance-queue', '--revision')
        eligible = self.call(*args, 2)
        self.assertEqual(eligible['eligible'], ['spec'])
        self.assertEqual(eligible['releases'], {'spec': ['build', 'design']})
        self.assertEqual(self.call(*args, 3)['blocked'], {'spec': ['held']})
        self.assertEqual(self.call(*args, 1)['eligible'], [])
        self.assertEqual(self.db.read_bytes(), original)

    def test_signoff_discovery_derives_the_existing_review_without_applying_it(self):
        self.edit(1, 'accept', 'spec')
        self.observe(2, 2, [{'id': 'build', 'spent': 1, 'remaining': 0},
                            {'id': 'design', 'spent': 1, 'remaining': 0}])
        original = self.db.read_bytes()
        derived = self.call('signoff-for', 'review', '--revision', 3)
        explicit = self.call('review-acceptance', 'design', 'build', '--revision', 3)
        self.assertEqual(derived['required'], ['build', 'design'])
        self.assertEqual(derived['review']['review_sha256'], explicit['review_sha256'])
        self.assertTrue(derived['target_released'])
        self.assertEqual(self.call('signoff-for', 'build', '--revision', 3)['required'], [])
        self.assertEqual(self.call('signoff-for', 'review', '--revision', 2)['status'], 'blocked')
        self.call('signoff-for', 'spec', '--revision', 3, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_target_timing_separates_shared_staff_from_weighted_dependency_windows(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'effort', 'build', 3)
        self.edit(3, 'effort', 'design', 2)
        self.edit(4, 'staff', 'Maker', 1)
        original = self.db.read_bytes()
        args = ('target-timing', 'review', '--finish-by', 5, '--revision')
        free, limited = self.call(*args, 4), self.call(*args, 5)
        self.assertEqual(free['windows'], limited['windows'])
        self.assertEqual({k: v['latest_start'] for k, v in free['windows'].items()},
                         {'spec': 1, 'build': 2, 'design': 3, 'review': 5})
        self.assertEqual(limited['critical'], ['build', 'review', 'spec'])
        self.assertEqual(limited['windows']['design']['slack'], 1)
        self.assertEqual((free['forecast_delay'], limited['forecast_delay']), (0, 2))
        self.assertEqual(limited['scheduled_margin'], -2)
        self.assertEqual(self.db.read_bytes(), original)

    def test_target_timing_uses_observed_remaining_work_and_marks_blockers(self):
        self.edit(1, 'accept', 'spec')
        self.edit(2, 'effort', 'build', 6)
        self.observe(3, 2, [{'id': 'build', 'spent': 1, 'remaining': 3}])
        args = ('target-timing', 'review', '--finish-by', 5, '--revision')
        row = self.call(*args, 4)
        self.assertNotIn('spec', row['windows'])
        self.assertEqual((row['earliest_finish'], row['dependency_margin']), (6, -1))
        self.assertEqual(row['windows']['build']['earliest_start'], 3)
        self.edit(4, 'open', 'design', 'pause', '--owner', 'ops')
        held = self.call(*args, 5)
        self.assertEqual(held['blockers']['design'], 'held')
        self.assertIsNone(held['scheduled_finish'])
        self.assertIsNone(held['forecast_delay'])
        self.call('target-timing', 'spec', '--finish-by', 5, '--revision', 5, ok=False)
        self.call('target-timing', 'review', '--finish-by', 0, '--revision', 5, ok=False)

    def test_capacity_calendar_clips_segments_and_includes_role_outages_after_finish(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'outage', 'Maker', 5, 6)
        original = self.db.read_bytes()
        args = ('capacity-calendar', '--revision', 3)
        report = self.call(*args, '--first', 2, '--last', 7)
        self.assertEqual((report['scheduled_worker_waves'], report['free_worker_waves']), (3, 9))
        self.assertEqual(report['intervals'][0]['active'], ['build', 'design'])
        closed = next(row for row in report['intervals'] if row['first'] == 5)
        self.assertEqual((closed['last'], closed['workers_free'], closed['role_free']['Maker']), (6, 2, 0))
        self.assertEqual(len(self.call(*args, '--first', 9, '--last', 10**9)['intervals']), 1)
        self.call(*args, '--first', 5, '--last', 4, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_bound_split_interruptions_and_find_later_available_chain(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'outage', 'Maker', 6, 8)
        original = self.db.read_bytes()
        args = ('fit-work', '--first', 4, '--need', 'Maker', 1, '--duration', 3, '--revision', 3)
        self.call(*args, '--last', 10, '--max-gap', 1, ok=False)
        self.call(*args, '--last', 10, '--split', '--max-gap', -1, ok=False)
        options = (*args, '--split', '--max-gap')
        self.assertEqual(self.call(*options, 3, '--last', 10)['segments'], [[4, 5], [9, 9]])
        short = self.call(*options, 2, '--last', 9)
        self.assertEqual((short['status'], short['shortfall'], short['segments']), ('no_fit', 1, None))
        self.assertEqual(self.call(*options, 0, '--last', 11)['segments'], [[9, 11]])
        self.assertEqual(self.db.read_bytes(), original)

    def test_split_fit_pauses_for_outage_and_never_offers_an_incomplete_plan(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'outage', 'Maker', 6, 6)
        self.edit(3, 'open', 'design', 'hold', '--owner', 'ops')
        original = self.db.read_bytes()
        args = ('fit-work', '--first', 4, '--last', 8, '--need', 'Analyst', 1, '--need', 'Maker', 1)
        self.assertEqual(self.call(*args, '--revision', 3, '--duration', 4)['status'], 'no_fit')
        report = self.call(*args, '--revision', 3, '--duration', 4, '--split')
        self.assertEqual(report['segments'], [[4, 5], [7, 8]])
        self.assertEqual(self.call(*args, '--revision', 3, '--duration', 3, '--split')['segments'], [[4, 5], [7, 7]])
        short = self.call(*args, '--revision', 3, '--duration', 5, '--split')
        self.assertEqual((short['status'], short['segments'], short['shortfall']), ('no_fit', None, 1))
        self.assertIsNone(self.call(*args, '--revision', 4, '--duration', 1, '--split')['segments'])
        self.assertEqual(self.db.read_bytes(), original)

    def test_combined_owners_release_only_work_without_other_holds(self):
        self.edit(1, 'open', 'design', 'a', '--owner', 'ops')
        self.edit(2, 'open', 'build', 'b', '--owner', 'qa')
        self.edit(3, 'open', 'review', 'c', '--owner', 'editor')
        original = self.db.read_bytes()
        args = ('owner-impact', '--revision')
        self.assertTrue(all('review' not in r['newly_scheduled'] for r in self.call(*args, 3)['owners']))
        both = ('--together', 'ops', 'qa')
        self.assertEqual(self.call(*args, 3, *both)['newly_scheduled'], ['build', 'design', 'review'])
        blocked = self.call(*args, 4, *both)
        self.assertEqual(blocked['newly_scheduled'], ['build', 'design'])
        self.assertEqual(blocked['remaining_holds'], {'c': ['review']})
        for other in ('ops', 'unknown'):
            self.call(*args, 3, '--together', 'ops', other, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_fit_work_respects_shared_workers_and_contiguous_ranges(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'outage', 'Maker', 6, 6)
        self.edit(3, 'open', 'review', 'hold', '--owner', 'ops')
        original = self.db.read_bytes()
        args = ('fit-work', '--first', 1, '--last', 10, '--duration', 2, '--need', 'Analyst', 1)
        pair = (*args, '--need', 'Maker', 1, '--revision')
        self.assertEqual(self.call(*pair, 1)['status'], 'no_fit')
        self.assertEqual(self.call(*pair, 2)['start_ranges'], [[4, 9]])
        self.assertEqual(self.call(*pair, 3)['start_ranges'], [[4, 4], [7, 9]])
        self.assertEqual(self.call(*args, '--revision', 3)['start_ranges'], [[3, 9]])
        self.assertIsNone(self.call(*pair, 4)['start_ranges'])
        self.call(*args, '--revision', 2, '--need', 'Analyst', 1, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_previews_track_unverified_deadlines_through_correction(self):
        self.edit(1, 'deadline', 'spec', 3)
        row = {'id': 'spec', 'spent': 2, 'remaining': 0}
        for rev, preview, edit, before, after in (
                (2, 'preview-observation', 'observe', [], ['spec']),
                (3, 'preview-amend', 'amend', ['spec'], [])):
            report = {'through_wave': 6, 'assignments': [row]}
            self.input.write_text(json.dumps(report), encoding='utf-8')
            original = self.db.read_bytes()
            impact = self.call(preview, self.input)['impact']
            self.assertEqual(self.db.read_bytes(), original)
            key = 'unverified_completion_deadlines'
            self.assertEqual(impact[key], {'before': before, 'after': after})
            self.assertEqual(impact['newly_late'], ['spec'] if edit == 'amend' else [])
            self.edit(rev, edit, self.input)
            comparison = self.call('compare', 'baseline', '--revision', rev, '--other-revision', rev + 1)
            self.assertEqual(comparison[key], impact[key])
            self.assertEqual(self.call('show')['forecast'][key], after)
            row['completed_wave'] = 5

    def test_workspace_pins_validated_source_and_reopens_independently(self):
        self.input.unlink()
        result = self.call('show')
        self.assertEqual(result['revision'], 1)
        self.assertEqual(result['source_sha256'], hashlib.sha256(self.source).hexdigest())
        self.assertEqual(result['forecast']['scheduled_finish'], 5)
        self.assertEqual(self.call('list')['scenarios'], [{'scenario': 'baseline', 'revision': 1}])

    def test_backup_captures_all_committed_scenarios_while_writer_is_active(self):
        output = self.root / 'saved #1.sqlite'
        with closing(sqlite3.connect(self.db)) as reader, closing(sqlite3.connect(self.db)) as writer:
            reader.execute('PRAGMA journal_mode=WAL')
            reader.execute('BEGIN')
            reader.execute('SELECT * FROM revisions').fetchall()
            self.edit(1, 'effort', 'build', 3)
            self.call('fork', 'trial', '--revision', 2, *self.actor)
            expected = self.call('list')['scenarios']
            history = self.call('history')
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("UPDATE revisions SET reason='pending' WHERE revision=2")
            saved = self.call('backup', '--output', output)
            writer.rollback()
        self.assertEqual(saved['workspace_format'], 1)
        self.assertEqual(saved['scenarios'], expected)
        self.assertEqual(self.call('list', db=output)['scenarios'], expected)
        self.assertEqual(self.call('history', db=output), history)
        self.call('staff', 'Maker', 0, '--expect', 1, *self.actor, db=output, scenario='trial')
        self.assertEqual(self.call('show', scenario='trial')['revision'], 1)
        self.assertFalse(self.call('show', db=output, scenario='trial')['forecast']['complete_forecast'])

    def test_backup_refuses_existing_output_and_damaged_history(self):
        self.edit(1, 'workers', 2)
        self.call('backup', '--output', self.input, ok=False)
        self.assertEqual(self.input.read_bytes(), self.source)
        output = self.root / 'backup.sqlite'
        journal = self.root / 'backup.sqlite-journal'
        journal.write_bytes(b'previous')
        self.call('backup', '--output', output, ok=False)
        self.assertFalse(output.exists())
        self.assertEqual(journal.read_bytes(), b'previous')
        journal.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE revisions SET digest='damaged' WHERE revision=1")
        self.assertEqual(self.call('show')['revision'], 2)
        self.call('backup', '--output', output, ok=False)
        self.assertFalse(output.exists())

    def test_estimate_set_replays_combined_impact_and_rolls_back_interruption(self):
        self.edit(1, 'deadline', 'review', 5)
        pairs = ('--set', 'spec', 2, '--set', 'build', 3)
        original = self.db.read_bytes()
        review = self.call('preview-estimates', *pairs, '--revision', 2)
        self.assertEqual(review['after_finish'], 8)
        self.assertEqual(review['impact']['newly_late'], ['review'])
        pin = ('--review-sha256', review['review_sha256'])
        for invalid in (('--set', 'spec', 1), ('--set', 'unknown', 2), ('--set', 'memo', 65),
                        (*pairs, '--set', 'spec', 3)):
            self.call('preview-estimates', *invalid, ok=False)
        self.edit(2, 'apply-estimates', *pin, *pairs[:-1], 4, ok=False)
        self.edit(1, 'apply-estimates', *pin, *pairs, ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TRIGGER interrupted BEFORE INSERT ON revisions WHEN NEW.revision=4 "
                       "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
        self.edit(2, 'apply-estimates', *pin, *pairs, ok=False)
        self.assertEqual(self.call('show')['revision'], 2)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TRIGGER interrupted')
        result = self.edit(2, 'apply-estimates', *pin, *pairs[3:], *pairs[:3])
        self.assertEqual((result['from_revision'], result['revision']), (2, 4))
        comparison = self.call('compare', 'baseline', '--revision', 2, '--other-revision', 4)
        self.assertEqual(review['impact'], {k: comparison[k] for k in review['impact']})
        wire = self.handoff(2, 4)
        self.assertTrue(self.review(self.root / 'handoff.json', wire['sha256'])['ok'])
        self.edit(4, 'accept', 'spec')
        self.call('preview-estimates', '--set', 'spec', 4, ok=False)
        self.input.write_text(json.dumps({'through_wave': 1, 'assignments': [
            {'id': 'memo', 'spent': 1, 'remaining': 1}]}), encoding='utf-8')
        self.edit(5, 'observe', self.input)
        self.call('preview-estimates', '--set', 'memo', 3, ok=False)

    def test_effort_room_preserves_deadlines_and_refuses_settled_work(self):
        self.edit(1, 'deadline', 'review', 6)
        original = self.db.read_bytes()
        result = self.call('effort-room', 'build', '--revision', 2, '--finish-by', 8)
        # At three waves the review finishes at six, before the final memo at seven.
        self.assertEqual(result['qualified'], [1, 2, 3])
        self.assertEqual(result['extra_waves'], 2)
        self.assertEqual(result['trials'][2]['finish'], 7)
        self.assertEqual(result['trials'][3]['late'], ['review'])
        self.assertEqual(result['trials'][-1]['value'], 64)
        self.assertEqual(self.db.read_bytes(), original)
        self.edit(2, 'accept', 'spec')
        self.call('effort-room', 'spec', '--revision', 3, '--finish-by', 8, ok=False)
        self.call('effort-room', 'missing', '--revision', 3, '--finish-by', 8, ok=False)
        self.call('effort-room', 'memo', '--revision', 3, '--finish-by', 0, ok=False)

    def test_outage_start_search_matches_individual_previews_and_skips_overlap(self):
        self.edit(1, 'outage', 'Maker', 5, 6)
        args = ('outage-starts', 'Maker', '--revision', 2, '--duration', 2, '--finish-by', 7)
        original = self.db.read_bytes()
        result = self.call(*args, '--first', 1, '--last', 5)
        for trial in result['trials'][:3]:
            compare = self.call('preview-staffing', '--revision', 2, '--outage', 'Maker',
                                trial['value'], trial['end'])
            self.assertEqual(trial['finish'], compare['after_finish'])
        self.assertEqual([r['problems'] for r in result['trials'][3:]], [['overlap'], ['overlap']])
        self.call(*args, '--first', 5, '--last', 4, ok=False)
        self.call(*args, '--first', 1, '--last', 65, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_shortlist_refuses_partial_or_uncertain_and_relaxed_plans(self):
        self.edit(1, 'deadline', 'review', 5)
        self.call('fork', 'trial', '--revision', 2, *self.actor)
        self.edit(1, 'open', 'build', 'wait', '--owner', 'maker', scenario='trial')
        self.edit(2, 'resolve', 'wait', scenario='trial')
        self.edit(3, 'clear-deadline', 'review', scenario='trial')
        self.edit(4, 'effort', 'memo', 2, scenario='trial')
        self.edit(2, 'accept', 'spec')
        self.edit(3, 'deadline', 'spec', 1)
        original = self.db.read_bytes()
        query = ('shortlist', '--revision', 2, '--finish-by', 5, '--candidate', 'baseline', 4)
        for rev in range(1, 6):
            query += ('--candidate', 'trial', rev)
        result = self.call(*query)
        self.assertEqual(result['qualified'], [{'scenario': 'trial', 'revision': rev} for rev in (1, 3)])
        rows = result['candidates']
        self.assertEqual(rows[0]['unverified_completion_deadlines'], ['spec'])
        self.assertIn('incomplete', rows[2]['problems'])
        self.assertEqual(rows[4]['relaxed_deadlines'], ['review'])
        self.assertIn('past_target', rows[5]['problems'])
        for pair in (('trial', 1), ('trial', 6), ('absent', 1)):
            self.call(*query, '--candidate', *pair, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

    def test_preview_joint_staffing_matches_a_fork_and_rejects_partial_proposals(self):
        self.edit(1, 'staff', 'Analyst', 0)
        self.edit(2, 'staff', 'Maker', 0)
        self.edit(3, 'deadline', 'review', 2)
        original = self.db.read_bytes()
        cmd = ('preview-staffing', '--revision', 4)
        for role in ('Analyst', 'Maker'):
            self.assertFalse(self.call(*cmd, '--staff', role, 2)['after_complete'])
        for bad in ((), ('--workers', 1, '--workers', 2), ('--staff', 'Maker', 0),
                    ('--staff', 'Maker', 1, '--staff', 'Maker', 2), ('--staff', 'Maker', 'many'),
                    ('--workers', 2, '--staff', 'Missing', 1), ('--staff', 'Maker', -1)):
            self.call(*cmd, *bad, ok=False)
        proposal = (*cmd, '--workers', 2, '--staff', 'Analyst', 2, '--staff', 'Maker', 2)
        preview = self.call(*proposal)
        self.assertTrue(preview['after_complete'])
        self.assertEqual(preview['after_finish'], 3)
        self.assertEqual(preview['impact']['newly_late'], ['review'])
        self.assertEqual(self.db.read_bytes(), original)

        self.call('fork', 'trial', '--revision', 4, *self.actor)
        self.edit(1, 'workers', 2, scenario='trial')
        self.edit(2, 'staff', 'Analyst', 2, scenario='trial')
        self.edit(3, 'staff', 'Maker', 2, scenario='trial')
        comparison = self.call('compare', 'trial')
        self.assertEqual(preview['impact'], {key: comparison[key] for key in preview['impact']})
        self.edit(4, 'workers', 3)
        self.assertEqual(self.call(*proposal), preview)

    def test_apply_staffing_commits_exact_review_or_no_partial_revisions(self):
        self.edit(1, 'outage', 'Maker', 2, 4)
        self.edit(2, 'staff', 'Maker', 1)
        options = ('--workers', 2, '--staff', 'Maker', 1, '--staff', 'Analyst', 2,
                   '--outage', 'Maker', 4, 5, '--remove-outage', 'Maker', 2, 4)
        preview = self.call('preview-staffing', *options, '--revision', 3)
        pin = ('--review-sha256', preview['review_sha256'])
        original = self.db.read_bytes()
        self.edit(3, 'apply-staffing', *pin, *options, '--staff', 'Reviewer', 1, ok=False)
        self.edit(2, 'apply-staffing', *pin, *options, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

        # Simulate a failed last write after the worker, role and removal rows.
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TRIGGER interrupted BEFORE INSERT ON revisions WHEN NEW.operation='outage' "
                       "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
        self.edit(3, 'apply-staffing', *pin, *options, ok=False)
        self.assertEqual(self.call('show')['revision'], 3)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TRIGGER interrupted')
        receipt = self.edit(3, 'apply-staffing', *pin, *options)
        self.assertEqual((receipt['from_revision'], receipt['revision']), (3, 7))
        events = self.call('history', '--limit', 4)['events']
        self.assertEqual([event['operation'] for event in events], ['outage', 'remove-outage', 'staff', 'workers'])
        self.assertTrue(all(event['detail']['review_sha256'] == pin[1] for event in events))
        comparison = self.call('compare', 'baseline', '--revision', 3, '--other-revision', 7)
        self.assertEqual(preview['impact'], {key: comparison[key] for key in preview['impact']})
        wire = self.handoff(3, 7)
        self.assertTrue(self.review(self.root / 'handoff.json', wire['sha256'])['ok'])
        self.edit(3, 'apply-staffing', *pin, *options, ok=False)
        self.assertEqual(self.call('show')['revision'], 7)

    def test_preview_reschedules_outages_before_recomputing_staffing(self):
        self.edit(1, 'deadline', 'review', 3)
        self.edit(2, 'outage', 'Maker', 2, 4)
        original = self.db.read_bytes()
        cmd = ('preview-staffing', '--revision', 3, '--workers', 2)
        new = ('--outage', 'Maker', 4, 5)
        old = ('--remove-outage', 'Maker', 2, 4)
        for bad in (new, old + old, ('--outage', 'Maker', 6, 'later'),
                    old + ('--outage', 'Unknown', 1, 2), old + new + ('--outage', 'Maker', 5, 6)):
            self.call(*cmd, *bad, ok=False)
        self.call('preview-staffing', *old, '--outage', 'Maker', 2, 4, ok=False)
        preview = self.call(*cmd, *new, *old)
        self.assertEqual(preview['outages'], {'Maker': [[4, 5]]})
        self.assertEqual(preview['after_finish'], 3)
        self.assertEqual(preview['impact']['no_longer_late'], ['review'])
        self.assertEqual(self.db.read_bytes(), original)
        self.call('fork', 'trial', '--revision', 3, *self.actor)
        self.edit(1, 'workers', 2, scenario='trial')
        self.edit(2, 'remove-outage', 'Maker', 2, 4, scenario='trial')
        self.edit(3, 'outage', 'Maker', 4, 5, scenario='trial')
        comparison = self.call('compare', 'trial')
        self.assertEqual(preview['impact'], {key: comparison[key] for key in preview['impact']})

    def test_preview_effort_replays_a_saved_revision_without_writing(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'deadline', 'review', 3)
        before = self.call('history')
        preview = self.call('preview-effort', 'design', 3, '--revision', 3)
        self.assertEqual((preview['previous_estimate'], preview['proposed_estimate']), (1, 3))
        self.assertEqual((preview['before_finish'], preview['after_finish']), (3, 5))
        self.assertTrue(preview['before_complete'] and preview['after_complete'])
        self.assertEqual(preview['impact']['assignments_changed']['review']['after']['finish'], 5)
        self.call('preview-effort', 'unknown', 3, ok=False)
        self.call('preview-effort', 'design', 0, ok=False)
        self.assertEqual(self.call('history'), before)
        self.edit(3, 'effort', 'design', 3)
        actual = self.call('compare', 'baseline', '--revision', 3, '--other-revision', 4)
        self.assertEqual(preview['impact'], {k: actual[k] for k in preview['impact']})
        self.assertEqual(self.call('preview-effort', 'design', 3, '--revision', 3), preview)

    def test_preview_effort_refuses_an_unchanged_saved_estimate(self):
        self.edit(1, 'effort', 'design', 3)
        before = self.db.read_bytes()
        refused = self.edit(2, 'effort', 'design', 3, ok=False)
        preview = self.call('preview-effort', 'design', 3, ok=False)
        self.assertEqual(preview['reason'], refused['reason'])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.call('preview-effort', 'design', 3, '--revision', 1)['previous_estimate'], 1)
        self.edit(2, 'effort', 'design', 4)
        self.call('preview-effort', 'design', 3, '--revision', 2, ok=False)
        self.assertEqual(self.call('preview-effort', 'design', 3)['previous_estimate'], 4)

    def test_preview_observation_matches_recorded_work_without_writing(self):
        self.observe(1, 1, [{'id': 'spec', 'spent': 1, 'remaining': 3}])
        self.edit(2, 'deadline', 'spec', 5)
        history = self.call('history')
        original_db = self.db.read_bytes()
        row = {'id': 'spec', 'spent': 2, 'remaining': 6}
        self.input.write_text(json.dumps({'through_wave': 2, 'assignments': [row]}), encoding='utf-8')
        saved_report = self.input.read_bytes()
        preview = self.call('preview-observation', self.input)
        self.assertEqual(preview['revision'], 3)
        self.assertEqual(preview['source_sha256'], hashlib.sha256(saved_report).hexdigest())
        self.assertEqual(preview['impact']['newly_late'], ['spec'])
        self.assertEqual(preview['impact']['assumptions_changed']['through_wave'], {'before': 1, 'after': 2})
        changed = preview['impact']['assignments_changed']['spec']
        self.assertEqual((changed['before']['finish'], changed['after']['finish']), (4, 8))
        self.input.write_text(json.dumps({'through_wave': 2, 'assignments': [row, {**row, 'id': 'unknown'}]}),
                              encoding='utf-8')
        self.call('preview-observation', self.input, ok=False)
        self.assertEqual(self.db.read_bytes(), original_db)
        self.assertEqual(self.call('history'), history)
        self.input.write_bytes(saved_report)
        self.edit(3, 'observe', self.input)
        actual = self.call('compare', 'baseline', '--revision', 3, '--other-revision', 4)
        self.assertEqual(preview['impact'], {key: actual[key] for key in preview['impact']})
        self.assertEqual(self.call('preview-observation', self.input, '--revision', 3), preview)

    def test_record_only_the_observation_bytes_that_were_previewed(self):
        row = {'id': 'spec', 'spent': 1, 'remaining': 1}
        report = {'through_wave': 1, 'assignments': [row]}
        self.input.write_text(json.dumps(report), encoding='utf-8')
        original = self.input.read_bytes()
        preview = self.call('preview-observation', self.input, '--revision', 1)
        pin = ('--expect-source-sha256', preview['source_sha256'])
        history = self.call('history')
        database = self.db.read_bytes()
        row['remaining'] = 5
        self.input.write_text(json.dumps(report), encoding='utf-8')
        refused = self.edit(1, 'observe', self.input, *pin, ok=False)
        self.assertIn('source changed', refused['reason'])
        self.assertEqual(self.db.read_bytes(), database)
        self.assertEqual(self.call('history'), history)
        self.input.write_bytes(original)
        self.edit(1, 'observe', self.input, *pin)
        event, = self.call('history', '--limit', 1)['events']
        self.assertEqual(event['detail']['source_sha256'], preview['source_sha256'])
        self.assertNotIn('expect_source_sha256', event['detail'])
        actual = self.call('compare', 'baseline', '--revision', 1, '--other-revision', 2)
        self.assertEqual(preview['impact'], {k: actual[k] for k in preview['impact']})
        self.edit(1, 'observe', self.input, *pin, ok=False)

    def test_preview_and_pin_a_correction_after_the_calendar_has_advanced(self):
        self.observe(1, 2, [{'id': 'spec', 'spent': 1, 'remaining': 3}])
        self.observe(2, 4, [])
        before = self.db.read_bytes()

        def correction(remaining, wave=2):
            row = {'id': 'spec', 'spent': 1, 'remaining': remaining}
            self.input.write_text(json.dumps({'through_wave': wave, 'assignments': [row]}), encoding='utf-8')

        correction(1, wave=1)
        self.call('preview-amend', self.input, ok=False)
        correction(3)
        self.call('preview-amend', self.input, ok=False)
        correction(1)
        self.call('preview-observation', self.input, ok=False)
        preview = self.call('preview-amend', self.input, '--revision', 3)
        self.assertEqual(preview['source_sha256'], hashlib.sha256(self.input.read_bytes()).hexdigest())
        changed = preview['impact']['assignments_changed']['spec']
        self.assertEqual((changed['before']['finish'], changed['after']['finish']), (7, 5))
        pin = ('--expect-source-sha256', preview['source_sha256'])
        correction(5)
        self.assertIn('source changed', self.edit(3, 'amend', self.input, *pin, ok=False)['reason'])
        self.assertEqual(self.db.read_bytes(), before)
        correction(1)
        self.edit(3, 'amend', self.input, *pin)
        actual = self.call('compare', 'baseline', '--revision', 3, '--other-revision', 4)
        self.assertEqual(preview['impact'], {key: actual[key] for key in preview['impact']})
        event, = self.call('history', '--limit', 1)['events']
        self.assertEqual(event['detail']['source_sha256'], preview['source_sha256'])
        self.assertNotIn('expect_source_sha256', event['detail'])
        self.edit(3, 'amend', self.input, *pin, ok=False)
        self.assertEqual(self.call('preview-amend', self.input, '--revision', 3), preview)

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

    def test_preview_overlapping_exceptions_and_compare_recorded_schedule(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'deadline', 'review', 2)
        self.edit(3, 'open', 'spec', 'source', '--owner', 'author')
        self.edit(4, 'open', 'build', 'input', '--owner', 'maker')
        original = self.db.read_bytes()
        partial = self.call('preview-resolve', 'source')
        self.assertEqual(partial['remaining_holds'], {'input': ['build', 'review']})
        self.assertEqual(partial['newly_scheduled'], ['design', 'spec'])
        self.assertFalse(partial['after_complete'])
        both = self.call('preview-resolve', 'input', 'source')
        self.assertEqual(both['newly_scheduled'], ['build', 'design', 'review', 'spec'])
        self.assertTrue(both['after_complete'])
        self.assertEqual(both['after_finish'], 3)
        self.assertEqual(both['impact']['newly_late'], ['review'])
        for bad in ('source', 'unknown'):
            self.call('preview-resolve', 'source', bad, ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.edit(5, 'resolve', 'source')
        self.call('preview-resolve', 'source', ok=False)
        self.edit(6, 'resolve', 'input')
        actual = self.call('compare', 'baseline', '--revision', 5)
        self.assertEqual(both['impact']['assignments_changed'], actual['assignments_changed'])
        self.assertEqual(self.call('preview-resolve', 'source', 'input', '--revision', 5), both)

    def test_resolve_by_task_groups_shared_holds_and_preserves_unrelated_work(self):
        self.edit(1, 'staff', 'Maker', 0)
        self.edit(2, 'open', 'spec', 'source', '--owner', 'author')
        self.edit(3, 'open', 'build', 'input', '--owner', 'maker')
        self.edit(4, 'open', 'memo', 'other', '--owner', 'editor')
        original = self.db.read_bytes()
        args = ('preview-resolve', '--for-task', 'review', '--for-task', 'design')
        result = self.call(*args)
        self.assertEqual(result['blocking'], {'review': ['input', 'source'], 'design': ['source']})
        self.assertEqual(result['owners'], {'input': 'maker', 'source': 'author'})
        self.assertEqual(result['status_after'], {'review': 'unstaffed', 'design': 'unstaffed'})
        exact = self.call('preview-resolve', 'source', 'input')
        self.assertEqual(result['review_sha256'], exact['review_sha256'])
        self.assertEqual(result['impact'], exact['impact'])
        self.call('preview-resolve', 'other', '--for-task', 'review', ok=False)
        self.call(*args, '--for-task', 'design', ok=False)
        self.call(*args, '--for-task', 'missing', ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.edit(5, 'apply-resolve', *result['selected'], '--review-sha256', result['review_sha256'])
        self.assertEqual(self.call('show')['forecast']['exception_impact'], {'other': ['memo']})
        self.call(*args, ok=False)
        self.assertEqual(self.call(*args, '--revision', 5), result)

    def test_reviewed_resolution_commits_all_or_none_and_replays(self):
        self.edit(1, 'open', 'spec', 'source', '--owner', 'author')
        self.edit(2, 'open', 'build', 'input', '--owner', 'maker')
        self.edit(3, 'open', 'memo', 'other', '--owner', 'editor')
        preview = self.call('preview-resolve', 'source', 'input')
        pin = ('--review-sha256', preview['review_sha256'])
        original = self.db.read_bytes()
        for keys in (('source',), ('input', 'input'), ('input', 'other')):
            self.edit(4, 'apply-resolve', *keys, *pin, ok=False)
        self.edit(3, 'apply-resolve', 'input', 'source', *pin, ok=False)
        self.assertEqual(self.db.read_bytes(), original)

        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TRIGGER interrupted BEFORE INSERT ON revisions WHEN NEW.revision=6 "
                       "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
        self.edit(4, 'apply-resolve', 'input', 'source', *pin, ok=False)
        self.assertEqual(self.call('show')['revision'], 4)
        self.assertEqual(self.call('preview-resolve', 'input', 'source'), preview)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TRIGGER interrupted')
        result = self.edit(4, 'apply-resolve', 'input', 'source', *pin)
        self.assertEqual((result['from_revision'], result['revision']), (4, 6))
        events = self.call('history', '--limit', 2)['events']
        self.assertEqual([e['detail']['key'] for e in events], ['source', 'input'])
        self.assertTrue(all(e['operation'] == 'resolve' and e['detail']['review_sha256'] == pin[1]
                            for e in events))
        actual = self.call('show')['forecast']
        self.assertEqual(actual['exception_impact'], {'other': ['memo']})
        self.assertEqual(actual['exceptions']['source']['resolved_by'], 'operator')
        self.assertEqual(actual['exceptions']['input']['resolution'], self.actor[-1])
        self.assertEqual(actual['scheduled_finish'], preview['after_finish'])
        wire = self.handoff(4, 6)
        self.assertTrue(self.review(self.root / 'handoff.json', wire['sha256'])['ok'])
        self.edit(6, 'apply-resolve', 'input', 'source', *pin, ok=False)
        self.assertEqual(self.call('show')['revision'], 6)

    def test_lifting_a_hold_does_not_supply_missing_staff(self):
        self.edit(1, 'staff', 'Maker', 0)
        self.edit(2, 'open', 'build', 'input', '--owner', 'maker')
        preview = self.call('preview-resolve', 'input')
        self.assertEqual(preview['newly_scheduled'], [])
        self.assertEqual(preview['remaining_holds'], {})
        self.assertEqual(preview['impact']['assignments_changed']['build']['after']['status'], 'unstaffed')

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

    def test_preview_cascading_invalidation_matches_both_decisions(self):
        self.edit(1, 'accept', 'spec')
        self.observe(2, 2, [{'id': 'build', 'spent': 1, 'remaining': 0}])
        for rev, key in enumerate(('build', 'design', 'review', 'memo'), 3):
            self.edit(rev, 'accept', key)
        for rev, action in ((7, ('depend', 'build', '--on', 'memo')), (9, ('retract', 'build'))):
            original = self.db.read_bytes()
            args = ('preview-' + action[0], *action[1:], '--revision', rev)
            preview = self.call(*args)
            self.assertEqual(preview['acceptance_removed'], ['build', 'review'])
            self.assertEqual(preview['new_rechecks'], ['build'])
            self.call('preview-depend', 'spec', '--on', 'review', ok=False)
            self.call('preview-depend', 'build', '--on', 'spec', ok=False)
            self.call('preview-retract', 'missing', ok=False)
            self.assertEqual(self.db.read_bytes(), original)
            self.edit(rev, *action)
            self.assertEqual(self.call('show')['forecast']['accepted'], ['design', 'memo', 'spec'])
            actual = self.call('compare', 'baseline', '--revision', rev, '--other-revision', rev + 1)
            self.assertEqual(preview['impact'], {key: actual[key] for key in preview['impact']})
            self.assertEqual(self.call(*args), preview)
            self.edit(rev, *action, ok=False)
            self.edit(rev + 1, 'restore', 7)

    def test_dependency_changes_visible_even_with_identical_timing(self):
        self.edit(1, 'depend', 'review', '--on', 'spec', '--on', 'design', '--on', 'build')
        cmp = self.call('compare', 'baseline', '--revision', 1)
        self.assertEqual(cmp['scheduled_finish_delta'], 0)
        self.assertEqual(list(cmp['assignments_changed']), ['review'])
        self.assertIn('spec', cmp['assignments_changed']['review']['after']['depends_on'])

    def test_restore_preview_binds_both_snapshots_and_reports_lost_work(self):
        self.edit(1, 'deadline', 'review', 3)
        self.edit(2, 'open', 'spec', 'needs-input', '--owner', 'author')
        self.edit(3, 'resolve', 'needs-input')
        self.observe(4, 2, [{'id': 'spec', 'spent': 2, 'remaining': 0}])
        self.edit(5, 'accept', 'spec')
        self.edit(6, 'accept', 'build')
        before = self.db.read_bytes()
        preview = self.call('preview-restore', 3)
        self.assertEqual(preview['acceptance_removed'], ['build', 'spec'])
        self.assertEqual(preview['observations_changed'], ['spec'])
        self.assertEqual(preview['reopened_exceptions'], ['needs-input'])
        self.assertEqual(preview['impact']['newly_unforecastable_deadlines'], ['review'])
        self.call('preview-restore', 7, ok=False)
        self.call('preview-restore', 6, '--revision', 4, ok=False)
        pin = ('--review-sha256', preview['review_sha256'])
        self.edit(7, 'restore', 2, *pin, ok=False)
        self.assertEqual(self.db.read_bytes(), before)
        self.edit(7, 'restore', 3, *pin)
        actual = self.call('compare', 'baseline', '--revision', 7)
        self.assertEqual(preview['impact'], {k: actual[k] for k in preview['impact']})
        self.assertEqual(self.call('preview-restore', 3, '--revision', 7), preview)
        undo = self.call('preview-restore', 7)
        self.assertEqual(undo['acceptance_restored'], ['build', 'spec'])
        self.assertEqual(undo['holds_removed'], ['needs-input'])
        self.edit(8, 'restore', 7, *pin, ok=False)
        self.edit(8, 'restore', 7, '--review-sha256', undo['review_sha256'])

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

    def observe(self, rev, wave, rows, *, amend=False, ok=True, scenario='baseline'):
        self.input.write_text(json.dumps({'through_wave': wave, 'assignments': rows}), encoding='utf-8')
        return self.edit(rev, 'amend' if amend else 'observe', self.input, ok=ok, scenario=scenario)

    def test_recheck_review_follows_approvals_and_inherited_holds_without_writing(self):
        self.assertEqual(self.call('review-rechecks')['items'], {})
        self.observe(1, 1, [{'id': 'spec', 'spent': 1, 'remaining': 0}])
        self.edit(2, 'accept', 'spec')
        child = {'id': 'build', 'spent': 1, 'remaining': 1}
        self.observe(3, 2, [child])
        self.observe(4, 4, [])
        self.edit(5, 'retract', 'spec')
        original = self.db.read_bytes()
        first = self.call('review-rechecks')
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual((first['ready'], first['blocked']), (['spec'], ['build']))
        self.assertEqual(first['items']['spec']['maximum_spent'], 4)
        self.assertEqual(first['items']['build']['unaccepted_prerequisites'], ['spec'])
        self.assertIsNone(first['items']['build']['maximum_spent'])
        self.observe(6, 4, [child], ok=False)
        self.edit(6, 'open', 'spec', 'upstream', '--owner', 'analyst')
        self.edit(7, 'open', 'build', 'local', '--owner', 'maker')
        held = self.call('review-rechecks')
        self.assertEqual(held['ready'], [])
        self.assertEqual(held['items']['build']['blocking_exceptions'], ['local', 'upstream'])
        self.edit(8, 'resolve', 'upstream')
        self.observe(9, 4, [{'id': 'spec', 'spent': 1, 'remaining': 0}])
        self.edit(10, 'accept', 'spec')
        self.assertEqual(self.call('review-rechecks')['items']['build']['blocking_exceptions'], ['local'])
        self.edit(11, 'resolve', 'local')
        review = self.call('review-rechecks')
        self.assertEqual(review['ready'], ['build'])
        self.assertEqual(review['items']['build']['maximum_spent'], 1)
        self.observe(12, 4, [dict(child, spent=2)], ok=False)
        self.observe(12, 4, [child])
        self.assertEqual(self.call('review-rechecks')['items'], {})
        self.assertEqual(self.call('review-rechecks', '--revision', 6), first)

    def test_collective_signoff_pins_evidence_and_releases_only_dependency_ready_children(self):
        self.edit(1, 'depend', 'build', '--on', 'memo', '--on', 'spec')
        self.observe(2, 1, [{'id': 'spec', 'spent': 1, 'remaining': 0, 'completed_wave': 1}])
        self.observe(3, 3, [{'id': 'memo', 'spent': 1, 'remaining': 0}])
        review = self.call('review-acceptance', 'spec', 'memo', '--revision', 4)
        reverse = self.call('review-acceptance', 'memo', 'spec', '--revision', 4)
        self.assertEqual(review, reverse)
        self.assertEqual(review['status'], 'ready')
        self.assertEqual(review['acceptance_wave'], 3)
        self.assertEqual(review['newly_dependency_ready'], ['build', 'design'])
        self.assertIsNone(review['items']['memo']['observation']['completed_wave'])
        self.assertEqual(review['items']['spec']['observation']['completed_wave'], 1)
        with closing(sqlite3.connect(self.db)) as conn:
            body, = conn.execute('SELECT snapshot FROM revisions WHERE revision=4').fetchone()
            format_before, = conn.execute('PRAGMA user_version').fetchone()
        self.assertEqual(review['snapshot_sha256'], hashlib.sha256(body.encode()).hexdigest())
        before = json.loads(body)
        hashes = {}
        for key, row in before['observations'].items():
            encoded = json.dumps(row, sort_keys=True, separators=(',', ':')).encode()
            hashes[key] = hashlib.sha256(encoded).hexdigest()
            self.assertEqual(review['items'][key]['observation_sha256'], hashes[key])

        self.edit(4, 'accept-batch', 'memo', 'spec', '--review-sha256', review['review_sha256'])
        with closing(sqlite3.connect(self.db)) as conn:
            after = json.loads(conn.execute('SELECT snapshot FROM revisions WHERE revision=5').fetchone()[0])
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], format_before)
        expected = {**before, 'accepted': ['memo', 'spec'], 'accepted_wave': {'memo': 3, 'spec': 3}}
        self.assertEqual(after, expected)
        event, = self.call('history', '--limit', 1)['events']
        self.assertEqual(event['operation'], 'accept')
        self.assertEqual(event['detail']['observation_sha256'], hashes)
        self.assertEqual(event['detail']['review_sha256'], review['review_sha256'])
        portable = self.handoff(4, 5)
        self.assertTrue(self.review(self.root / 'handoff.json', portable['sha256'])['ok'])
        self.edit(5, 'restore', 4)
        self.assertEqual(self.call('show')['forecast']['accepted'], [])
        self.assertEqual(self.call('review-acceptance', 'spec', 'memo', '--revision', 4), review)

    def test_collective_signoff_rejects_any_blocker_without_partial_approval(self):
        self.observe(1, 1, [{'id': 'spec', 'spent': 1, 'remaining': 0},
                            {'id': 'memo', 'spent': 1, 'remaining': 1}])
        unfinished = self.call('review-acceptance', 'spec', 'memo', '--revision', 2)
        self.assertEqual(unfinished['items']['memo']['blockers'], ['unfinished'])
        self.observe(2, 2, [{'id': 'memo', 'spent': 2, 'remaining': 0}])
        ready = self.call('review-acceptance', 'spec', 'memo', '--revision', 3)
        self.edit(3, 'open', 'memo', 'memo-hold', '--owner', 'reviewer')
        source = self.db.read_bytes()
        blocked = self.call('review-acceptance', 'spec', 'memo', '--revision', 4)
        self.assertEqual(blocked['status'], 'blocked')
        self.assertEqual(blocked['newly_dependency_ready'], [])
        self.assertEqual(blocked['items']['spec']['blockers'], [])
        self.assertEqual(blocked['items']['memo']['blockers'], ['held'])
        for revision, pin in ((4, blocked['review_sha256']), (3, ready['review_sha256'])):
            self.edit(revision, 'accept-batch', 'spec', 'memo', '--review-sha256', pin, ok=False)
        for targets in [('spec', 'spec'), ('spec',), ('spec', 'absent'), ('spec',) * 65]:
            self.call('review-acceptance', *targets, '--revision', 4, ok=False)
        missing = self.call('review-acceptance', 'build', 'design', '--revision', 4)
        self.assertEqual(missing['items']['build']['unaccepted_prerequisites'], ['spec'])
        self.assertIn('no_observation', missing['items']['build']['blockers'])
        self.assertEqual(self.db.read_bytes(), source)

    def test_collective_signoff_digest_scope_concurrent_writes_and_reopened_copy(self):
        self.observe(1, 2, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('memo', 'spec')])
        token = self.call('review-acceptance', 'spec', 'memo', '--revision', 2)['review_sha256']
        self.call('fork', 'other', '--revision', 1, *self.actor)
        self.observe(1, 2, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('memo', 'spec')],
                     scenario='other')
        source = self.db.read_bytes()
        args = ('accept-batch', 'spec', 'memo', '--review-sha256')
        self.edit(2, *args, token, scenario='other', ok=False)
        self.edit(2, *args, '0' * 64, ok=False)
        self.assertEqual(self.db.read_bytes(), source)
        command = [sys.executable, str(CLI), str(self.db), *args, token, '--expect', '2', *self.actor]
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = list(pool.map(lambda _: subprocess.run(command, capture_output=True, timeout=20), range(2)))
        self.assertEqual(sorted(row.returncode for row in runs), [0, 1])
        backup = self.root / 'recovered.sqlite'
        with closing(sqlite3.connect(self.db)) as conn, closing(sqlite3.connect(backup)) as target:
            conn.backup(target)
        self.assertEqual(self.call('history', db=backup), self.call('history'))
        self.assertEqual(self.call('show', db=backup)['forecast']['accepted'], ['memo', 'spec'])
        self.assertEqual(self.call('show', db=backup, scenario='other')['forecast']['accepted'], [])

    def signoff(self, revision, *members, scenario='baseline'):
        report = self.call('review-acceptance', *members, '--revision', revision, scenario=scenario)
        return self.edit(revision, 'accept-batch', *members, '--review-sha256', report['review_sha256'],
                         scenario=scenario)

    def test_recall_selectively_preserves_independent_approval_and_later_planning(self):
        self.edit(1, 'depend', 'design')
        self.observe(2, 2, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('design', 'spec')])
        self.signoff(3, 'design', 'spec')
        self.observe(4, 4, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('memo', 'build')])
        self.signoff(5, 'memo', 'build')
        self.edit(6, 'accept', 'review')
        self.edit(7, 'deadline', 'memo', 9)
        self.edit(8, 'staff', 'Maker', 0)
        review = self.call('review-recall', 4, '--revision', 9)
        self.assertEqual(review['status'], 'ready')
        self.assertEqual(review['cohort'], ['design', 'spec'])
        removed = ['build', 'design', 'review', 'spec']
        self.assertEqual(review['acceptances_removed'], removed)
        self.assertEqual(review['observations_to_recheck'], ['build', 'design', 'spec'])
        original = self.db.read_bytes()
        self.edit(9, 'recall-signoff', 4, '--review-sha256', '0' * 64, ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.edit(9, 'recall-signoff', 4, '--review-sha256', review['review_sha256'])
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute('SELECT snapshot FROM revisions WHERE revision IN (9,10) ORDER BY revision')
            before, after = [json.loads(row[0]) for row in rows]
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 5)
        expected = copy.deepcopy(before)
        expected['accepted'] = ['memo']
        for key in removed:
            del expected['accepted_wave'][key]
            if key in expected['observations']:
                expected['observations'][key]['needs_recheck'] = True
        self.assertEqual(after, expected)
        self.assertEqual(self.call('history', '--limit', 1)['events'][0]['detail'],
                         {k: v for k, v in review.items() if k != 'ok'})
        result = self.handoff(9, 10)
        wire = self.root / 'handoff.json'
        doc = json.loads(wire.read_bytes())
        self.assertTrue(doc['format'].endswith('/v3'))
        self.assertEqual(doc['frames'][1]['recalled_tasks'], [2, 5])
        self.assertTrue(self.review(wire, result['sha256'])['ok'])
        # A nonbinding calendar change keeps this forecast digest, but violates the recall transition.
        doc['frames'][1]['inputs']['workers'] += 1
        wire.write_text(json.dumps(doc), encoding='utf-8')
        self.review(wire, hashlib.sha256(wire.read_bytes()).hexdigest(), ok=False)
        self.edit(10, 'restore', 9)
        self.assertEqual(self.call('review-recall', 4, '--revision', 11)['status'], 'ready')

    def test_recall_traces_same_wave_reapproval_discarded_and_inherited_decisions(self):
        reports = [{'id': key, 'spent': 1, 'remaining': 0} for key in ('memo', 'spec')]
        self.observe(1, 1, reports)
        self.signoff(2, 'memo', 'spec')
        self.call('fork', 'child', '--revision', 3, *self.actor)
        self.call('fork', 'nested', '--revision', 1, *self.actor, scenario='child')
        inquiry = ('review-recall', 3, '--source-scenario', 'baseline')
        self.assertEqual(self.call(*inquiry, '--revision', 1, scenario='nested')['status'], 'ready')
        self.edit(3, 'retract', 'memo')
        self.observe(4, 1, [reports[0]])
        self.edit(5, 'accept', 'memo')
        live = self.call('show')['forecast']['assignments']
        old = self.call('show', '--revision', 3)['forecast']['assignments']
        self.assertEqual(live['memo']['accepted_wave'], old['memo']['accepted_wave'])
        refused = self.call(*inquiry, '--revision', 6)
        self.assertEqual((refused['status'], refused['superseded_members']), ('superseded', ['memo']))
        stable = self.db.read_bytes()
        self.edit(6, 'recall-signoff', 3, '--review-sha256', refused['review_sha256'], ok=False)
        self.assertEqual(self.db.read_bytes(), stable)
        self.edit(6, 'restore', 3)
        self.assertEqual(self.call(*inquiry, '--revision', 7)['status'], 'ready')
        self.edit(7, 'restore', 2)
        self.signoff(8, 'memo', 'spec')
        self.assertEqual(self.call(*inquiry, '--revision', 9)['status'], 'outside_lineage')
        self.assertEqual(self.call('review-recall', 9, '--revision', 1, '--source-scenario', 'baseline',
                                   scenario='nested')['status'], 'outside_lineage')

    def test_recall_checks_source_receipt_and_competing_commits_reopen_once(self):
        self.edit(1, 'deadline', 'spec', 5)
        self.observe(2, 2, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('spec', 'memo')])
        self.signoff(3, 'spec', 'memo')
        token = self.call('review-recall', 4, '--revision', 4)['review_sha256']
        damaged = self.root / 'altered-receipt.sqlite'
        with closing(sqlite3.connect(self.db)) as source, closing(sqlite3.connect(damaged)) as target:
            source.backup(target)
            event = json.loads(target.execute('SELECT detail FROM revisions WHERE revision=4').fetchone()[0])
            event['observation_sha256']['spec'] = '0' * 64
            target.execute('UPDATE revisions SET detail=? WHERE revision=4', (json.dumps(event),))
            target.commit()
        stable = damaged.read_bytes()
        self.call('recall-signoff', 4, '--expect', 4, '--review-sha256', token, *self.actor,
                  db=damaged, ok=False)
        self.assertEqual(stable, damaged.read_bytes())
        command = [sys.executable, str(CLI), str(self.db), 'recall-signoff', '4', '--expect', '4',
                   '--review-sha256', token, *self.actor]
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(lambda _: subprocess.run(command, capture_output=True, timeout=20), range(2)))
        self.assertEqual(sorted(result.returncode for result in attempts), [0, 1])
        backup = self.root / 'reopened.sqlite'
        with closing(sqlite3.connect(self.db)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        outcomes = self.call('commitment-outcomes', '--commitment-revision', 2, '--revision', 5, db=backup)
        self.assertEqual(outcomes['assignments']['spec']['event']['operation'], 'recall-signoff')
        self.assertEqual(self.call('history', db=backup), self.call('history'))
        self.assertEqual(self.call('show', db=backup)['forecast']['accepted'], [])

    def test_recall_receipt_and_effect_are_rechecked_by_retrospective_and_export(self):
        self.edit(1, 'deadline', 'spec', 5)
        self.observe(2, 2, [{'id': key, 'spent': 1, 'remaining': 0} for key in ('spec', 'memo')])
        self.signoff(3, 'memo', 'spec')
        token = self.call('review-recall', 4, '--revision', 4)['review_sha256']
        self.edit(4, 'recall-signoff', 4, '--review-sha256', token)
        for name, bad_receipt in [('incorrect-members', True), ('incorrect-effect', False)]:
            altered = self.root / (name + '.sqlite')
            with closing(sqlite3.connect(self.db)) as source, closing(sqlite3.connect(altered)) as dest:
                source.backup(dest)
                if bad_receipt:
                    detail = json.loads(dest.execute('SELECT detail FROM revisions WHERE revision=5').fetchone()[0])
                    detail['cohort'] = ['memo', 'design']
                    dest.execute('UPDATE revisions SET detail=? WHERE revision=5', (json.dumps(detail),))
                else:
                    body = json.loads(dest.execute('SELECT snapshot FROM revisions WHERE revision=5').fetchone()[0])
                    body['deadlines']['spec'] = 6
                    raw = json.dumps(body, sort_keys=True, separators=(',', ':'))
                    dest.execute('UPDATE revisions SET snapshot=?,digest=? WHERE revision=5',
                                 (raw, hashlib.sha256(raw.encode()).hexdigest()))
                dest.commit()
            saved = altered.read_bytes()
            error = self.call('commitment-outcomes', '--commitment-revision', 2, '--revision', 5,
                              db=altered, ok=False)
            self.assertIn('recall', error['reason'])
            self.handoff(5, 5, name + '.json', db=altered, ok=False)
            self.assertFalse((self.root / (name + '.json')).exists())
            self.assertEqual(altered.read_bytes(), saved)

    def test_actuals_preserve_original_estimate_and_forecast_only_remaining_waves(self):
        self.edit(1, 'effort', 'build', 4)
        self.edit(2, 'accept', 'spec')
        self.edit(3, 'deadline', 'build', 4)
        self.edit(4, 'outage', 'Maker', 3, 3)
        self.observe(5, 2, [{'id': 'build', 'spent': 1, 'remaining': 4}])
        row = self.call('show')['forecast']['assignments']['build']
        self.assertEqual((row['effort'], row['observed']['spent'], row['remaining_effort']), (4, 1, 4))
        self.assertEqual((row['segments'], row['expected_variance'], row['late_by']), ([[4, 7]], 1, 3))
        self.edit(6, 'effort', 'build', 2)
        row = self.call('show')['forecast']['assignments']['build']
        self.assertEqual((row['effort'], row['observed']['baseline_effort'], row['finish']), (2, 4, 7))
        self.edit(7, 'accept', 'build', ok=False)
        result = self.call('compare', 'baseline', '--revision', 5)
        self.assertEqual(result['observed_effort_delta'], 1)
        self.assertEqual(result['assumptions_changed']['through_wave'], {'before': 0, 'after': 2})

    def test_observed_completion_waits_for_acceptance_then_releases_descendants(self):
        self.edit(1, 'accept', 'spec')
        self.edit(2, 'accept', 'design')
        self.edit(3, 'deadline', 'build', 2)
        self.observe(4, 5, [{'id': 'build', 'spent': 2, 'remaining': 0, 'completed_wave': 3}])
        before = self.call('show')['forecast']['assignments']
        self.assertEqual((before['build']['status'], before['build']['finish'], before['build']['late_by']),
                         ('awaiting_acceptance', 3, 1))
        self.assertEqual(before['review']['status'], 'waiting_for_acceptance')
        self.edit(5, 'accept', 'build')
        self.assertEqual(self.call('show')['forecast']['assignments']['build']['accepted_wave'], 5)
        self.assertGreaterEqual(self.call('show')['forecast']['assignments']['review']['finish'], 6)
        self.observe(6, 5, [{'id': 'review', 'spent': 1, 'remaining': 1}], ok=False)
        self.edit(6, 'retract', 'spec')
        self.assertEqual(self.call('show')['forecast']['assignments']['build']['observed']['spent'], 2)
        self.edit(7, 'accept', 'build', ok=False)

    def test_delayed_report_cannot_establish_lateness_without_exact_finish(self):
        self.edit(1, 'deadline', 'spec', 3)
        self.observe(2, 6, [{'id': 'spec', 'spent': 2, 'remaining': 0}])
        forecast = self.call('show')['forecast']
        row = forecast['assignments']['spec']
        self.assertEqual(row['observed']['completed_by_wave'], 6)
        self.assertIsNone(row['finish'])
        self.assertIsNone(row['late_by'])
        self.assertEqual(forecast['unverified_completion_deadlines'], ['spec'])
        self.observe(3, 6, [{'id': 'spec', 'spent': 2, 'remaining': 0, 'completed_wave': 2}], amend=True)
        self.assertEqual(self.call('show')['forecast']['assignments']['spec']['late_by'], 0)
        self.observe(4, 7, [{'id': 'spec', 'spent': 2, 'remaining': 0}])
        self.assertEqual(self.call('show')['forecast']['assignments']['spec']['finish'], 2)
        self.observe(5, 7, [{'id': 'spec', 'spent': 2, 'remaining': 0, 'completed_wave': 1}], amend=True, ok=False)

    def test_mistaken_reopening_can_be_corrected_back_to_known_finish(self):
        self.edit(1, 'deadline', 'spec', 3)
        done = {'id': 'spec', 'spent': 2, 'remaining': 0}
        self.observe(2, 6, [dict(done, completed_wave=5)])
        original = self.call('show')['forecast']['assignments']['spec']['observed']
        self.observe(3, 7, [dict(done, spent=3, remaining=1)])
        self.observe(4, 7, [dict(done, completed_wave=7)], amend=True, ok=False)
        self.observe(4, 7, [done], amend=True)
        row = self.call('show')['forecast']['assignments']['spec']
        self.assertEqual((row['finish'], row['late_by']), (5, 2))
        for key in ('earliest_completion', 'completed_by_wave', 'completed_wave'):
            self.assertEqual(row['observed'][key], original[key])
        self.observe(5, 7, [dict(done, spent=3, completed_wave=7)], amend=True)
        self.assertEqual(self.call('show')['forecast']['assignments']['spec']['finish'], 7)
        self.observe(6, 7, [dict(done, completed_wave=4)], amend=True)
        self.assertEqual(self.call('show')['forecast']['assignments']['spec']['finish'], 4)

    def test_mistaken_reopen_preserves_an_uncertain_completion_interval(self):
        done = {'id': 'spec', 'spent': 2, 'remaining': 0}
        self.observe(1, 5, [done])
        self.observe(2, 6, [done])
        self.observe(3, 6, [dict(done, remaining=1)], amend=True)
        self.observe(4, 6, [done], amend=True)
        row = self.call('show')['forecast']['assignments']['spec']['observed']
        self.assertEqual((row['earliest_completion'], row['completed_by_wave'], row['completed_wave']),
                         (2, 5, None))

    def test_amend_repeated_completion_preserves_earlier_exact_finish(self):
        self.edit(1, 'deadline', 'spec', 3)
        spec = {'id': 'spec', 'spent': 2, 'remaining': 0}
        self.observe(2, 6, [dict(spec, completed_wave=5)])
        memo = {'id': 'memo', 'spent': 1, 'remaining': 2}
        self.observe(3, 7, [spec, memo])
        self.call('preview-amend', self.input, ok=False)
        self.observe(4, 7, [spec, memo], amend=True, ok=False)
        corrected = [spec, dict(memo, remaining=1)]
        self.input.write_text(json.dumps({'through_wave': 7, 'assignments': corrected}), encoding='utf-8')
        impact = self.call('preview-amend', self.input)['impact']
        self.assertEqual(list(impact['assignments_changed']), ['memo'])
        self.assertEqual(impact['unverified_completion_deadlines'], {'before': [], 'after': []})
        self.observe(4, 7, corrected, amend=True)
        forecast = self.call('show')['forecast']
        self.assertEqual(forecast['assignments']['spec']['finish'], 5)
        self.assertEqual(forecast['late'], ['spec'])
        self.observe(5, 7, [dict(spec, completed_wave=3)], amend=True)
        self.assertEqual(self.call('show')['forecast']['late'], [])

    def test_checkpoint_correction_uses_prior_floor_and_preserves_history(self):
        self.observe(1, 2, [{'id': 'spec', 'spent': 1, 'remaining': 4}])
        self.observe(2, 4, [{'id': 'spec', 'spent': 3, 'remaining': 2}])
        self.observe(3, 4, [{'id': 'spec', 'spent': 2, 'remaining': 2}], ok=False)
        self.observe(3, 2, [{'id': 'spec', 'spent': 1, 'remaining': 2}], amend=True, ok=False)
        self.observe(3, 4, [{'id': 'spec', 'spent': 0, 'remaining': 1}], amend=True, ok=False)
        self.observe(3, 4, [{'id': 'spec', 'spent': 2, 'remaining': 3}], amend=True)
        history = self.call('history')['events']
        self.assertEqual(history[0]['detail']['assignments'], [{'id': 'spec', 'spent': 2, 'remaining': 3}])
        self.assertEqual(history[0]['detail']['source_sha256'], hashlib.sha256(self.input.read_bytes()).hexdigest())
        self.assertEqual(self.call('show', '--revision', 3)['forecast']['observed_worker_waves'], 3)
        self.edit(4, 'restore', 3)
        self.assertEqual(self.call('show')['forecast']['observed_worker_waves'], 3)

    def test_idle_and_parallel_reports_use_one_scenario_calendar(self):
        self.edit(1, 'workers', 2)
        self.observe(2, 1, [{'id': 'spec', 'spent': 1, 'remaining': 2},
                            {'id': 'memo', 'spent': 1, 'remaining': 1}])
        forecast = self.call('show')['forecast']
        self.assertEqual((forecast['through_wave'], forecast['observed_worker_waves']), (1, 2))
        self.observe(3, 9000, [])
        self.edit(4, 'outage', 'Analyst', 9001, 12000)
        self.edit(5, 'deadline', 'memo', 12000)
        report = self.call('show')['forecast']
        self.assertEqual((report['through_wave'], report['observed_worker_waves']), (9000, 2))
        self.assertEqual(report['assignments']['memo']['segments'], [[12001, 12001]])
        self.observe(6, 8999, [], ok=False)

    def test_upgrade_is_atomic_and_historical_formats_reopen(self):
        def format_number():
            with closing(sqlite3.connect(self.db)) as conn:
                return conn.execute('PRAGMA user_version').fetchone()[0]
        self.assertEqual(format_number(), 1)
        valid = {'id': 'spec', 'spent': 1, 'remaining': 1}
        for bad in ({'id': 'unknown', 'spent': 1, 'remaining': 1}, valid,
                    {'id': 'memo', 'spent': True, 'remaining': 1},
                    {'id': 'memo', 'spent': 1, 'remaining': 0, 'completed_wave': 3}):
            self.observe(1, 2, [valid, bad], ok=False)
            self.assertEqual(format_number(), 1)
            self.assertEqual(self.call('show')['revision'], 1)
        self.observe(1, 2, [valid])
        self.assertEqual(format_number(), 2)
        self.call('fork', 'legacy', '--revision', 1, *self.actor)
        self.assertEqual(self.call('show', scenario='legacy')['forecast']['through_wave'], 0)
        self.call('fork', 'observed', '--revision', 2, *self.actor)
        self.assertEqual(self.call('show', scenario='observed')['forecast']['through_wave'], 2)
        self.edit(2, 'restore', 1)
        self.assertEqual(format_number(), 2)
        self.assertEqual(self.call('show')['forecast']['observed_worker_waves'], 0)

    def test_duplicate_acceptance_cannot_redate_an_earlier_accepted_output(self):
        self.edit(1, 'accept', 'spec')
        self.observe(2, 3, [{'id': 'build', 'spent': 2, 'remaining': 1}])
        self.edit(3, 'accept', 'spec', ok=False)
        self.assertIsNone(self.call('show')['forecast']['assignments']['spec']['accepted_wave'])
        self.observe(3, 3, [{'id': 'build', 'spent': 3, 'remaining': 0}], amend=True)

    def test_corrupt_head_recovers_by_fork_from_last_good_checkpoint(self):
        self.observe(1, 3, [{'id': 'memo', 'spent': 2, 'remaining': 1}])
        self.observe(2, 4, [{'id': 'memo', 'spent': 3, 'remaining': 0}])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE revisions SET snapshot='{}' WHERE scenario='baseline' AND revision=3")
        self.call('show', ok=False)
        self.edit(3, 'restore', 2, ok=False)
        self.call('fork', 'recovered', '--revision', 2, *self.actor)
        recovered = self.call('show', scenario='recovered')
        self.assertEqual(recovered['forecast']['assignments']['memo']['observed']['spent'], 2)
        self.assertEqual(self.call('list')['scenarios'][0]['revision'], 3)

    def test_dependency_revisions_hold_stale_estimates_until_operator_rechecks(self):
        self.edit(1, 'accept', 'spec')
        self.observe(2, 2, [{'id': 'build', 'spent': 1, 'remaining': 2}])
        self.edit(3, 'depend', 'build', '--on', 'memo', '--on', 'spec')
        held = self.call('show')['forecast']
        self.assertEqual(held['assignments']['build']['status'], 'needs_recheck')
        self.assertEqual(held['assignments']['review']['status'], 'waiting_for_recheck')
        self.assertEqual(held['observed_worker_waves'], 1)
        self.assertIsNone(held['remaining_worker_waves'])
        self.assertIsNone(self.call('compare', 'baseline', '--revision', 3)['remaining_effort_delta'])
        self.observe(4, 2, [{'id': 'build', 'spent': 1, 'remaining': 1}], ok=False)
        self.edit(4, 'accept', 'memo')
        self.observe(5, 2, [{'id': 'build', 'spent': 1, 'remaining': 1}])
        row = self.call('show')['forecast']['assignments']['build']
        self.assertEqual((row['status'], row['remaining_effort'], row['observed']['spent']), ('scheduled', 1, 1))

    def test_exact_completion_must_follow_an_earlier_unfinished_observation(self):
        self.observe(1, 3, [{'id': 'spec', 'spent': 2, 'remaining': 1}])
        self.observe(2, 5, [{'id': 'spec', 'spent': 2, 'remaining': 0, 'completed_wave': 3}], ok=False)
        self.observe(2, 5, [{'id': 'spec', 'spent': 2, 'remaining': 0, 'completed_wave': 4}])
        self.assertEqual(self.call('show')['forecast']['assignments']['spec']['finish'], 4)
        self.observe(3, 5, [{'id': 'spec', 'spent': 2, 'remaining': 0, 'completed_wave': 3}], amend=True, ok=False)

    def handoff(self, first, last, name='handoff.json', *, db=None, ok=True):
        return self.call('handoff', '--from-revision', first, '--revision', last,
                         '--output', self.root / name, db=db, ok=ok)

    def review(self, path, expected, *args, ok=True):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'review_handoff.py'),
                                 str(path), '--sha256', expected, *map(str, args)],
                                cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0 if ok else 1, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_review_fork_tracks_edits_against_the_saved_origin(self):
        self.edit(1, 'deadline', 'review', 6)
        self.call('fork', 'trial', '--revision', 2, *self.actor)
        self.edit(2, 'clear-deadline', 'review')
        self.edit(3, 'effort', 'build', 2)
        self.edit(4, 'staff', 'Maker', 0)
        self.edit(1, 'deadline', 'review', 5, scenario='trial')
        self.edit(2, 'effort', 'build', 2, scenario='trial')
        self.edit(3, 'depend', 'design', scenario='trial')
        original = self.db.read_bytes()
        args = ('review-fork', 'trial', '--source-revision', 4)
        report = self.call(*args, '--revision', 5)
        self.assertEqual(report['base_revision'], 2)
        groups = report['changes']
        self.assertEqual(groups['conflicts'], [{'field': 'deadline', 'key': 'review',
                                                  'base': 6, 'destination': None, 'source': 5}])
        self.assertEqual([item['field'] for item in groups['matching']], ['effort'])
        self.assertEqual([item['field'] for item in groups['destination_only']], ['role_cap'])
        self.assertEqual([item['field'] for item in groups['source_only']], ['depends_on'])
        self.call(*args, '--revision', 1, ok=False)
        self.call('review-fork', 'baseline', '--source-revision', 3, '--revision', 4,
                  scenario='trial', ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE revisions SET detail=? WHERE scenario='trial' AND revision=1",
                       (json.dumps({'from_scenario': 'baseline', 'from_revision': 3}),))
        self.call(*args, '--revision', 5, ok=False)

    def test_recipient_compares_across_parts_and_follows_deadline_transitions(self):
        for rev in range(1, 16):
            self.edit(rev, 'deadline', 'build', rev)
        self.edit(16, 'deadline', 'build', 1)
        self.edit(17, 'clear-deadline', 'build')
        archive = self.root / 'received.zip'
        receipt = self.call('handoff', '--archive', '--from-revision', 1, '--revision', 18, '--output', archive)
        args = (archive, receipt['sha256'], '--archive')
        compare = self.review(*args, '--compare', 16, 17)
        single = self.handoff(16, 18)
        path = self.root / 'handoff.json'
        self.assertEqual(compare['tasks'], self.review(path, single['sha256'], '--compare', 16, 17)['tasks'])
        changes = self.review(*args, '--deadline-changes')['changes']
        self.assertEqual(changes[-2]['after']['assessment'], 'late')
        self.assertIsNone(changes[-1]['after'])
        self.assertEqual(self.review(path, single['sha256'], '--deadline-changes')['changes'], changes[-2:])
        self.review(archive, '0' * 64, '--archive', ok=False)
        gap = self.root / 'gap.zip'
        self.handoff(18, 18, 'last.json')
        with zipfile.ZipFile(archive) as source, zipfile.ZipFile(gap, 'x') as target:
            first = source.namelist()[0]
            target.writestr(first, source.read(first))
            target.writestr('handoff-18-18.json', (self.root / 'last.json').read_bytes())
        self.review(gap, hashlib.sha256(gap.read_bytes()).hexdigest(), '--archive', '--revision', 1, ok=False)

    def test_archive_is_complete_replayable_and_exclusive(self):
        for rev in range(1, 18):
            self.edit(rev, 'deadline', 'build', rev)
        output = self.root / 'review.zip'
        args = ('handoff', '--archive', '--from-revision', 1, '--revision', 18, '--output')
        original = self.db.read_bytes()
        result = self.call(*args, output)
        raw = output.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result['sha256'])
        self.assertEqual([part['frames'] for part in result['parts']], [16, 2])
        revisions = []
        with zipfile.ZipFile(output) as bundle:
            self.assertEqual(bundle.namelist(), [item['file'] for item in result['parts']])
            for item in result['parts']:
                path = self.root / item['file']
                self.handoff(item['from_revision'], item['revision'], path.name)
                self.assertEqual(path.read_bytes(), bundle.read(path.name))
                evidence = self.review(path, item['sha256'])
                revisions.extend(row['revision'] for row in evidence['timeline'])
        self.assertEqual(revisions, list(range(1, 19)))
        self.call(*args, output, ok=False)
        self.assertEqual(output.read_bytes(), raw)
        self.assertEqual(self.db.read_bytes(), original)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM revisions WHERE revision=17")
        target = self.root / 'partial.zip'
        self.call(*args, target, ok=False)
        self.assertFalse(target.exists())

    def test_detached_role_load_counts_concurrent_work_and_omits_outage_gaps(self):
        self.edit(1, 'workers', 3)
        self.edit(2, 'effort', 'build', 2)
        self.edit(3, 'outage', 'Maker', 3, 4)
        self.edit(4, 'staff', 'Maker', 1)
        self.edit(5, 'staff', 'Maker', 0)
        receipt = self.handoff(4, 6)
        path = self.root / 'handoff.json'
        self.db.unlink()
        raw = path.read_bytes()
        result = self.review(path, receipt['sha256'], '--role', 2)
        rows = result['timeline']
        # Build runs at 2 and 5. Design runs at 2, then at 6 when the cap drops.
        self.assertEqual([row['scheduled_worker_waves'] for row in rows], [3, 3, 0])
        self.assertEqual([row['cap'] for row in rows], [None, 1, 0])
        self.assertEqual([row['peak_workers'] for row in rows], [2, 1, 0])
        self.assertEqual([row['peak_wave'] for row in rows], [2, 2, None])
        self.assertEqual([row['unscheduled_tasks'] for row in rows], [[], [], [1, 2]])
        self.assertEqual([task['remaining_effort'] for task in rows[-1]['tasks']], [2, 1])
        for alias in (0, 4):
            self.review(path, receipt['sha256'], '--role', alias, ok=False)
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_blockers_include_hidden_causes_and_unique_downstream_tasks(self):
        self.edit(1, 'open', 'spec', 'pending', '--owner', 'author')
        self.edit(2, 'staff', 'Maker', 0)
        self.edit(3, 'resolve', 'pending')
        self.edit(4, 'staff', 'Maker', 2)
        self.edit(5, 'accept', 'spec')
        self.observe(6, 2, [{'id': 'build', 'spent': 1, 'remaining': 1},
                            {'id': 'design', 'spent': 1, 'remaining': 0}])
        self.edit(7, 'depend', 'build', '--on', 'memo', '--on', 'spec')
        self.edit(8, 'staff', 'Maker', 0)
        self.edit(9, 'accept', 'design')
        receipt = self.handoff(1, 10)
        expected = []
        for revision in range(1, 11):
            forecast = self.call('show', '--revision', revision)['forecast']['assignments']
            expected.append([i for i, (_, task) in enumerate(sorted(forecast.items()), 1)
                             if task['status'] not in ('scheduled', 'accepted')])
        self.db.unlink()
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        rows = self.review(path, receipt['sha256'], '--blockers')['timeline']
        self.assertEqual([row['blocked_tasks'] for row in rows], expected)
        self.assertEqual(rows[0]['sources'], [])
        # The source at task 5 reaches review through two paths. Both Makers also lack staff.
        self.assertEqual(rows[2]['sources'], [
            {'task': 1, 'role': 2, 'causes': ['unstaffed'], 'affected_tasks': [1, 4]},
            {'task': 2, 'role': 2, 'causes': ['unstaffed'], 'affected_tasks': [2, 4]},
            {'task': 5, 'role': 1, 'causes': ['held'], 'affected_tasks': [1, 2, 4, 5]}])
        self.assertEqual([item['causes'] for item in rows[8]['sources']],
                         [['needs_recheck', 'unstaffed'], ['awaiting_acceptance']])
        self.assertEqual([item['task'] for item in rows[9]['sources']], [1])
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_staffing_preview_matches_planner_and_preserves_holds(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'deadline', 'review', 3)
        self.edit(3, 'staff', 'Maker', 0)
        self.edit(4, 'open', 'spec', 'pending', '--owner', 'author')
        receipt = self.handoff(3, 5)
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        self.call('fork', 'trial', '--revision', 4, *self.actor)
        self.edit(1, 'workers', 1, scenario='trial')
        self.edit(2, 'staff', 'Maker', 2, scenario='trial')
        actual = self.call('show', scenario='trial')['forecast']
        self.db.unlink()
        args = (path, receipt['sha256'], '--preview-staffing')
        rows = self.review(*args, 1, '--staff', 2, 2)['timeline']
        self.assertEqual([row['revision'] for row in rows], [3, 4, 5])
        self.assertEqual([row['before_complete'] for row in rows], [True, False, False])
        self.assertEqual([row['after_complete'] for row in rows], [True, True, False])
        self.assertEqual([row['after_finish'] for row in rows[:2]], [5, 5])
        self.assertEqual(rows[1]['after_finish'], actual['scheduled_finish'])
        self.assertEqual(rows[1]['newly_scheduled'], [1, 2, 4])
        self.assertEqual(rows[0]['newly_late'], [4])
        self.assertEqual(actual['late'], ['review'])
        self.assertEqual(rows[2]['still_held'], [1, 2, 4, 5])
        unchanged = self.review(*args, 2)['timeline']
        self.assertTrue(all(not row['changes'] for row in unchanged))
        self.assertFalse(unchanged[1]['after_complete'])
        stopped = self.review(*args, 2, '--staff', 1, 0, '--staff', 2, 2)['timeline'][0]
        self.assertEqual(stopped['no_longer_scheduled'], [1, 2, 3, 4, 5])
        for bad in [(0,), (65,), (1, '--staff', 4, 1), (1, '--staff', 1, -1),
                    (1, '--staff', 2, 1, '--staff', 2, 2), (1, '--preview-staffing', 2)]:
            self.review(*args, *bad, ok=False)
        self.review(path, receipt['sha256'], '--staff', 1, 1, ok=False)
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_resolution_preview_matches_actual_calendar_and_keeps_other_blocks(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'deadline', 'review', 2)
        self.edit(3, 'open', 'spec', 'input', '--owner', 'author')
        self.edit(4, 'open', 'spec', 'scope', '--owner', 'author')
        self.edit(5, 'open', 'build', 'unit', '--owner', 'builder')
        self.edit(6, 'staff', 'Maker', 0)
        self.edit(7, 'staff', 'Maker', 2)
        receipt = self.handoff(3, 8)
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        for revision, key in enumerate(('input', 'scope', 'unit'), 8):
            self.edit(revision, 'resolve', key)
        actual = self.call('show')['forecast']
        self.db.unlink()
        args = (path, receipt['sha256'], '--preview-resolve')
        preview = self.review(*args, 5, 1)
        self.assertEqual(preview['preview_resolve'], [1, 5])
        rows = preview['timeline']
        self.assertEqual([row['removed_exceptions'] for row in rows], [0, 1, 2, 3, 3, 3])
        self.assertEqual(rows[0]['changes'], [])
        self.assertEqual(rows[-1]['after_finish'], actual['scheduled_finish'])
        self.assertTrue(rows[-1]['after_complete'])
        self.assertEqual(rows[-1]['newly_scheduled'], [1, 2, 4, 5])
        self.assertEqual(rows[-1]['newly_late'], [4])
        self.assertEqual(actual['late'], ['review'])
        self.assertFalse(rows[-2]['after_complete'])
        self.assertEqual(rows[-2]['newly_scheduled'], [5])
        self.assertEqual(rows[-2]['still_held'], [])
        partial = self.review(*args, 5)['timeline'][-1]
        self.assertEqual(partial['still_held'], [1, 4])
        self.assertEqual(partial['newly_scheduled'], [2, 5])
        for invalid in [(5, 5), (5, 3), (0,), (6,)]:
            self.review(*args, *invalid, ok=False)
        self.review(path, '0' * 64, '--preview-resolve', 5, ok=False)
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_task_trace_finds_overlapping_holds_hidden_by_an_endpoint_comparison(self):
        self.edit(1, 'open', 'memo', 'unrelated', '--owner', 'writer')
        self.edit(2, 'open', 'spec', 'first', '--owner', 'author')
        self.edit(3, 'open', 'build', 'second', '--owner', 'author')
        self.edit(4, 'resolve', 'first')
        self.edit(5, 'resolve', 'second')
        receipt = self.handoff(2, 6)
        self.db.unlink()
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        args = (path, receipt['sha256'])
        self.assertEqual(self.review(*args, '--compare', 2, 6)['tasks'], [])
        # Review (4) depends on spec (5) through both build (1) and design (2).
        trace = self.review(*args, '--task', 4)['timeline']
        self.assertEqual([row['revision'] for row in trace], list(range(2, 7)))
        self.assertEqual([row['hold_sources'] for row in trace], [[], [5], [1, 5], [1], []])
        self.assertEqual([row['forecast']['status'] for row in trace],
                         ['scheduled', 'held', 'held', 'held', 'scheduled'])
        self.assertTrue(all(row['inputs']['due'] is None for row in trace))
        direct = self.review(*args, '--task', 1)['timeline'][2]
        self.assertEqual(direct['hold_sources'], [1, 5])
        self.assertEqual(direct['inputs']['open_exceptions'], 1)
        for alias in (0, 6):
            self.review(*args, '--task', alias, ok=False)
        self.review(path, '0' * 64, '--task', 4, ok=False)
        self.assertEqual(path.read_bytes(), raw)

    def test_portable_promises_preserve_uncertainty_and_cleared_dates(self):
        self.edit(1, 'deadline', 'spec', 3)
        done = {'id': 'spec', 'spent': 2, 'remaining': 0}
        self.observe(2, 6, [done])
        self.edit(3, 'deadline', 'spec', 6)
        self.edit(4, 'clear-deadline', 'spec')
        self.edit(5, 'deadline', 'memo', 8)
        receipt = self.handoff(1, 6)
        path = self.root / 'handoff.json'
        self.db.unlink()
        timeline = self.review(path, receipt['sha256'], '--commitments-at', 2)['timeline']
        self.assertTrue(all(len(frame['commitments']) == 1 for frame in timeline))
        last = timeline[-1]['commitments'][0]
        self.assertEqual(last, {'task': 5, 'original_due': 3, 'current_due': None, 'basis': 'observation',
                                'assessment': 'uncertain', 'variance_min': -1, 'variance_max': 3})
        edits = self.review(path, receipt['sha256'], '--deadline-edits')['edits']
        self.assertEqual([r['kind'] for r in edits], ['added', 'extended', 'removed', 'added'])
        self.assertEqual((edits[1]['previous_rule'], edits[1]['current_rule']), ('uncertain', 'on_time'))
        self.assertIsNone(edits[2]['current_rule'])
        self.review(path, receipt['sha256'], '--commitments-at', 1, ok=False)
        self.review(path, receipt['sha256'], '--commitments-at', 7, ok=False)
        self.review(path, '0' * 64, '--deadline-edits', ok=False)

    def test_portable_promises_distinguish_acceptance_from_completion(self):
        self.edit(1, 'deadline', 'spec', 3)
        self.edit(2, 'accept', 'spec')
        self.edit(3, 'deadline', 'spec', 2)
        receipt = self.handoff(2, 4)
        path = self.root / 'handoff.json'
        edit, = self.review(path, receipt['sha256'], '--deadline-edits')['edits']
        self.assertEqual(edit['kind'], 'tightened')
        self.assertEqual((edit['previous_rule'], edit['current_rule']), ('unknown', 'unknown'))
        row = self.review(path, receipt['sha256'], '--commitments-at', 2)['timeline'][-1]['commitments'][0]
        self.assertEqual(row['basis'], 'unavailable')
        self.assertIsNone(row['variance_min'])

    def test_detached_deadline_timeline_separates_forecasts_from_observations(self):
        self.edit(1, 'deadline', 'spec', 3)
        self.edit(2, 'deadline', 'build', 1)
        done = {'id': 'spec', 'spent': 2, 'remaining': 0}
        self.observe(3, 5, [done])
        self.observe(4, 5, [dict(done, completed_wave=4)], amend=True)
        self.edit(5, 'clear-deadline', 'spec')
        self.edit(6, 'accept', 'spec')
        self.edit(7, 'accept', 'build')
        receipt = self.handoff(1, 8)
        self.db.unlink()
        path = self.root / 'handoff.json'
        original = path.read_bytes()
        plain = self.review(path, receipt['sha256'])['timeline']
        self.assertNotIn('deadlines', plain[0])
        timeline = self.review(path, receipt['sha256'], '--deadlines')['timeline']
        self.assertEqual([row['revision'] for row in timeline], list(range(1, 9)))
        self.assertEqual(timeline[0]['deadlines'], [])
        # Sorted task aliases are build=1 and spec=5. A date can become
        # certain without changing the aggregate finish.
        risks = [{row['task']: row for row in rev['deadlines']} for rev in timeline]
        self.assertEqual(risks[1][5]['assessment'], 'on_time')
        self.assertEqual(risks[2][1]['basis'], 'forecast')
        self.assertEqual(risks[2][1]['assessment'], 'late')
        self.assertEqual(risks[3][1]['basis'], 'unavailable')
        self.assertEqual(risks[3][5], {'task': 5, 'due': 3, 'status': 'awaiting_acceptance',
                                      'basis': 'observation', 'assessment': 'uncertain',
                                      'late_by_min': 0, 'late_by_max': 2})
        self.assertEqual(risks[4][5]['assessment'], 'late')
        self.assertEqual((risks[4][5]['late_by_min'], risks[4][5]['late_by_max']), (1, 1))
        self.assertNotIn(5, risks[5])
        self.assertEqual(risks[7][1]['assessment'], 'unknown')
        self.assertEqual(risks[7][1]['status'], 'accepted')
        self.review(path, '0' * 64, '--deadlines', ok=False)
        self.assertEqual(path.read_bytes(), original)

    def test_completion_interval_proves_lateness_but_not_the_exact_amount(self):
        self.edit(1, 'deadline', 'spec', 2)
        self.observe(2, 3, [{'id': 'spec', 'spent': 2, 'remaining': 1}])
        self.observe(3, 5, [{'id': 'spec', 'spent': 2, 'remaining': 0}])
        result = self.call('show')['forecast']
        row = result['assignments']['spec']
        self.assertEqual((row['late_by'], row['late_by_min'], row['late_by_max']), (None, 2, 3))
        self.assertIn('spec', result['late'])
        self.assertNotIn('spec', result['unverified_completion_deadlines'])
        receipt = self.handoff(3, 4)
        reviewed = self.review(self.root / 'handoff.json', receipt['sha256'], '--revision', 4)
        self.assertIn((2, 3), [(r['late_by_min'], r['late_by_max']) for r in reviewed['forecast']['tasks']])

    def test_handoff_is_private_range_pinned_and_byte_deterministic(self):
        source = json.loads(self.source)
        for item in source['assignments']:
            item['id'] = 'SECRET_id_' + item['id']
            item['depends_on'] = ['SECRET_id_' + key for key in item['depends_on']]
            item['brief']['task'] = 'SECRET_private_instructions'
            item['brief']['role'] = 'SECRET_role_' + item['brief']['role']
            item['output'] = 'SECRET_output_' + item['id']
        source['objective'] = 'SECRET_objective'
        self.input.write_text(json.dumps(source), encoding='utf-8')
        db = self.root / 'SECRET_workspace.sqlite'
        actor = ('--actor', 'SECRET_actor', '--reason', 'SECRET_rationale')
        self.call('init', self.input, *actor, db=db)
        self.call('open', 'SECRET_id_spec', 'SECRET_exception', '--owner', 'SECRET_owner',
                  '--expect', 1, *actor, db=db)
        first = self.handoff(1, 2, db=db)
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), first['sha256'])
        self.assertNotIn(b'SECRET_', raw)
        private = self.call('handoff-map', '--revision', 2, db=db)
        self.assertEqual(private['tasks'][0], {'task': 1, 'assignment': 'SECRET_id_build'})
        self.assertIn({'role': 1, 'label': 'SECRET_role_Analyst'}, private['roles'])
        self.call('fork', 'SECRET_sibling', '--revision', 2, *actor, db=db)
        self.call('resolve', 'SECRET_exception', '--expect', 2, *actor, db=db)
        again = self.handoff(1, 2, 'again.json', db=db)
        self.assertEqual(raw, (self.root / 'again.json').read_bytes())
        self.assertEqual(first, again)
        self.assertEqual([r['decision'] for r in self.review(path, first['sha256'])['timeline']], ['init', 'open'])

    def test_detached_review_replays_amendments_acceptance_and_compares_evidence(self):
        self.edit(1, 'accept', 'spec')
        self.observe(2, 2, [{'id': 'build', 'spent': 1, 'remaining': 3}])
        self.observe(3, 2, [{'id': 'build', 'spent': 2, 'remaining': 1}], amend=True)
        self.observe(4, 3, [{'id': 'build', 'spent': 3, 'remaining': 0, 'completed_wave': 3}])
        self.edit(5, 'accept', 'build')
        receipt = self.handoff(2, 6)
        self.db.unlink()
        self.input.unlink()
        p = self.root / 'handoff.json'
        sequence = self.review(p, receipt['sha256'])['timeline']
        self.assertEqual([r['decision'] for r in sequence], ['accept', 'observe', 'amend', 'observe', 'accept'])
        comparison = self.review(p, receipt['sha256'], '--compare', 3, 4)
        self.assertEqual(comparison['totals']['observed_worker_waves'], {'before': 1, 'after': 2})
        self.assertEqual(comparison['tasks'][0]['task'], 1)
        step = self.review(p, receipt['sha256'], '--revision', 5)['forecast']
        self.assertEqual(step['tasks'][0]['status'], 'awaiting_acceptance')
        self.review(p, receipt['sha256'], '--revision', 1, ok=False)
        self.assertFalse(self.db.exists())

    def test_handoff_gates_exact_bytes_shape_relationships_and_digest(self):
        self.handoff(1, 1)
        p = self.root / 'handoff.json'
        good = p.read_bytes()
        original = json.loads(good)
        def reject(mutator):
            packet = copy.deepcopy(original)
            mutator(packet['frames'][0])
            raw = json.dumps(packet).encode('utf-8')
            p.write_bytes(raw)
            self.review(p, hashlib.sha256(raw).hexdigest(), ok=False)
        self.review(p, '0' * 64, ok=False)
        reject(lambda frame: frame.update(decision='run text'))
        reject(lambda frame: frame.update(secret='unexpected'))
        reject(lambda frame: frame.update(forecast_sha256='0' * 64))
        reject(lambda frame: frame['inputs']['tasks'][0].update(role=True))
        reject(lambda frame: frame['inputs']['tasks'][0].update(depends_on=[1]))
        reject(lambda frame: frame['inputs']['tasks'][0].update(accepted=True))
        malformed = b'{"format":"x","format":"y"}'
        p.write_bytes(malformed)
        self.review(p, hashlib.sha256(malformed).hexdigest(), ok=False)
        p.write_bytes(good + b' ')
        self.review(p, hashlib.sha256(good).hexdigest(), ok=False)

    def test_handoff_ranges_and_exclusive_output_preserve_the_source(self):
        for revision in range(1, 18):
            self.edit(revision, 'effort', 'spec', 1 + revision)
        snapshot = self.db.read_bytes()
        self.handoff(2, 17)
        self.handoff(2, 17, ok=False)
        self.handoff(1, 17, 'too-many.json', ok=False)
        self.handoff(2, 19, 'missing.json', ok=False)
        self.handoff(4, 3, 'reversed.json', ok=False)
        self.handoff(1, 1, self.db.name, ok=False)
        self.assertEqual(snapshot, self.db.read_bytes())
        for name in ('too-many.json', 'missing.json', 'reversed.json'):
            self.assertFalse((self.root / name).exists())

    def test_corrupt_in_range_blocks_export_but_verified_prior_range_is_available(self):
        self.edit(1, 'effort', 'spec', 2)
        self.edit(2, 'effort', 'spec', 3)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE revisions SET snapshot='{}' WHERE revision=2")
        self.handoff(1, 3, 'unverified.json', ok=False)
        self.assertFalse((self.root / 'unverified.json').exists())
        receipt = self.handoff(1, 1)
        self.assertEqual(self.review(self.root / 'handoff.json', receipt['sha256'])['timeline'][0]['revision'], 1)

    def test_exporters_competing_for_one_path_create_one_complete_packet(self):
        target = self.root / 'shared.json'
        cmd = [sys.executable, str(CLI), str(self.db), 'handoff', '--from-revision', '1',
               '--revision', '1', '--output', str(target)]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: subprocess.run(cmd, capture_output=True, text=True, timeout=20),
                                    range(2)))
        self.assertEqual(sorted(r.returncode for r in results), [0, 1])
        receipt = json.loads(next(r.stdout for r in results if not r.returncode))
        self.assertEqual(len(self.review(target, receipt['sha256'])['timeline']), 1)

    def test_reviewer_rejects_impossible_completion_even_for_rehashed_evidence(self):
        self.observe(1, 3, [{'id': 'spec', 'spent': 2, 'remaining': 0}])
        self.edit(2, 'accept', 'spec')
        self.handoff(3, 3)
        path = self.root / 'handoff.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        for mutation in ('early_finish', 'early_acceptance'):
            packet = copy.deepcopy(original)
            row = next(t for t in packet['frames'][0]['inputs']['tasks'] if t['observed'])
            if mutation == 'early_finish':
                row['observed']['earliest_completion'] = 1
            else:
                row['accepted_wave'] = 1
            raw = json.dumps(packet).encode('utf-8')
            path.write_bytes(raw)
            self.review(path, hashlib.sha256(raw).hexdigest(), ok=False)

    def test_detached_joint_preview_resumes_work_that_neither_change_can_schedule(self):
        self.edit(1, 'workers', 2)
        self.edit(2, 'deadline', 'review', 2)
        self.edit(3, 'staff', 'Maker', 0)
        self.edit(4, 'open', 'spec', 'source', '--owner', 'writer')
        receipt = self.handoff(3, 5)
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        self.edit(5, 'resolve', 'source')
        self.edit(6, 'staff', 'Maker', 2)
        actual = self.call('show')['forecast']
        self.db.unlink()
        args = (path, receipt['sha256'])
        staff = ('--preview-staffing', 2, '--staff', 2, 2)
        clear = ('--preview-resolve', 5)
        for change in (staff, clear):
            self.assertFalse(self.review(*args, *change)['timeline'][-1]['after_complete'])
        result = self.review(*args, *staff, *clear)
        self.assertEqual(result, self.review(*args, *clear, *staff))
        self.assertEqual(result['preview_resolve'], [5])
        self.assertEqual(result['preview_staffing'], {'workers': 2, 'staff': [[2, 2]]})
        rows = result['timeline']
        self.assertEqual([row['removed_exceptions'] for row in rows], [0, 0, 1])
        self.assertTrue(all(row['after_complete'] for row in rows))
        self.assertEqual(rows[-1]['newly_scheduled'], [1, 2, 4, 5])
        self.assertEqual(rows[-1]['after_finish'], actual['scheduled_finish'])
        self.assertEqual(actual['scheduled_finish'], 3)
        self.assertEqual(rows[-1]['newly_late'], [4])
        self.assertEqual(actual['late'], ['review'])
        for extra in [(5,), (2,), ('--staff', 2, 0)]:
            self.review(*args, *staff, *clear, *extra, ok=False)
        conflict = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'review_handoff.py'),
                                   str(path), '--sha256', args[1], '--preview-resolve', '5', '--blockers'],
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual((conflict.returncode, conflict.stdout), (2, ''))
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_finish_target_search_matches_forks_and_distinguishes_holds(self):
        self.edit(1, 'deadline', 'review', 2)
        self.edit(2, 'staff', 'Maker', 1)
        self.edit(3, 'open', 'spec', 'later', '--owner', 'reader')
        self.edit(4, 'resolve', 'later')
        self.edit(5, 'staff', 'Maker', 2)
        self.edit(6, 'outage', 'Maker', 2, 3)
        receipt = self.handoff(2, 7)
        path = self.root / 'handoff.json'
        raw = path.read_bytes()
        finishes = []
        for count in range(1, 6):
            name = 'trial' + str(count)
            self.call('fork', name, '--revision', 2, *self.actor)
            if count != 1:
                self.edit(1, 'workers', count, scenario=name)
            finishes.append(self.call('show', scenario=name)['forecast']['scheduled_finish'])
        self.assertEqual(finishes, [5, 3, 3, 3, 3])
        self.db.unlink()
        args = (path, receipt['sha256'], '--finish-by')
        result = self.review(*args, 3)
        self.assertEqual(result['finish_by'], 3)
        rows = result['timeline']
        self.assertEqual([r['status'] for r in rows], ['met', 'missed', 'blocked', 'missed', 'met', 'missed'])
        self.assertEqual([r['minimum_workers'] for r in rows], [2, None, None, None, 2, None])
        self.assertEqual(rows[0]['finish'], finishes[1])
        self.assertEqual(rows[0]['late_tasks'], [4])
        self.assertEqual(self.review(*args, 5)['timeline'][0]['minimum_workers'], 1)
        self.assertEqual(self.review(*args, 1)['timeline'][0]['status'], 'missed')
        for target in (0, 2**53):
            self.review(*args, target, ok=False)
        self.assertEqual(path.read_bytes(), raw)

    def test_detached_finish_target_respects_the_observation_cutoff(self):
        self.observe(1, 3, [{'id': 'spec', 'spent': 2, 'remaining': 1}])
        self.observe(2, 4, [{'id': 'spec', 'spent': 3, 'remaining': 0}])
        for revision, name in enumerate(('spec', 'memo', 'build', 'design', 'review'), 3):
            self.edit(revision, 'accept', name)
        receipt = self.handoff(2, 8)
        args = (self.root / 'handoff.json', receipt['sha256'], '--finish-by')
        self.assertEqual(self.review(*args, 3)['timeline'][0]['status'], 'elapsed')
        rows = self.review(*args, 6)['timeline']
        self.assertEqual(rows[0]['minimum_workers'], 2)
        self.assertEqual(rows[-1]['status'], 'no_work')
        self.assertIsNone(rows[-1]['minimum_workers'])
