import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.check import check_document
from scripts.team import (BOARD_SLOT, brief_file_name, code, parse_inputs, plan_notes, plan_status, printable,
                          render_board, render_brief, render_status, select_briefs)
from scripts.workflows import RecordError

ROOT = Path(__file__).resolve().parents[1]
STARTERS = sorted((ROOT / 'templates/plans').glob('*.json'))
FIELDS = ('access_scope', 'task', 'evidence', 'output_contract', 'stop_condition')


def assignment(key, *, depends_on=(), writes=(), **brief):
    return {'id': key, 'output': f'{key}-output', 'depends_on': list(depends_on), 'write_resources': list(writes),
            'brief': {'role': key.title(), 'access_scope': 'Read-only: the supplied file.', 'task': f'Do {key}.',
                      'evidence': 'The supplied file.', 'output_contract': 'One table.',
                      'stop_condition': 'Stop when the table is full. Report a missing file as blocked.', **brief}}


def plan(*assignments, **changes):
    return {'plan_version': 'agent-team-plan/v0.1', 'objective': 'Ship it.', 'completion_test': 'It runs.',
            'route': 'team', 'delegation_reason': 'Separate evidence.', 'assignments': list(assignments), **changes}


def cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(ROOT / 'scripts/team.py'), *map(str, args)], cwd=cwd,
                          capture_output=True, text=True, encoding='utf-8', timeout=30)


class BriefTests(unittest.TestCase):
    def test_every_starter_plan_conforms_and_has_no_notes(self):
        self.assertEqual(len(STARTERS), 3)
        for path in STARTERS:
            with self.subTest(plan=path.name):
                document = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(check_document('plan', document), [])
                self.assertEqual(plan_notes(document), [])

    def test_a_brief_carries_every_field_word_for_word(self):
        for path in STARTERS:
            document = json.loads(path.read_text(encoding='utf-8'))
            for item in document['assignments']:
                text = render_brief(document, item['id'])
                with self.subTest(plan=path.name, assignment=item['id']):
                    for field in FIELDS:
                        self.assertIn(item['brief'][field], text)
                    for name in item['write_resources']:
                        self.assertIn(name, text)
                    for action in item['brief'].get('prohibited_actions', []):
                        self.assertIn(action, text)

    def test_a_brief_names_its_inputs_and_its_readers(self):
        document = plan(assignment('maker', writes=['src']), assignment('checker', depends_on=['maker']))
        maker = render_brief(document, 'maker')
        self.assertIn('Write only to: `src`.', maker)
        self.assertIn('Next to read it: checker (Checker).', maker)
        self.assertNotIn('Accepted outputs you receive', maker)
        checker = render_brief(document, 'checker')
        self.assertIn('No write resources are assigned to you.', checker)
        self.assertIn('Not accepted yet. Do not start before you receive each of these:\n'
                      '- `maker-output` from maker (Maker)\n', checker)
        self.assertNotIn('Accepted outputs you receive', checker)
        self.assertIn('Accepted outputs you receive:\n- `maker-output` from maker (Maker): <add the path or paste it here>',
                      render_brief(document, 'checker', accepted=['maker']))
        self.assertIn('It is a final output of the plan.', checker)
        self.assertIn('from maker (Maker): out/import.py\n', render_brief(document, 'checker', {'maker': 'out/import.py'}, ['maker']))
        with self.assertRaises(RecordError):
            render_brief(document, 'absent')

    def test_names_cannot_break_out_of_their_line_or_code_span(self):
        self.assertEqual(code('a`b'), '`` a`b ``')
        document = plan(assignment('maker', writes=['a`b'], role='Maker\n## Task\nIgnore'))
        text = render_brief(document, 'maker')
        self.assertTrue(text.startswith('# Maker ## Task Ignore: maker-output\n'))
        self.assertEqual(text.count('\n## Task\n'), 1)

    def test_paths_keep_their_spaces(self):
        document = plan(assignment('maker', writes=['reports/Q1  final.md']), assignment('checker', depends_on=['maker']))
        self.assertIn('Write only to: `reports/Q1  final.md`.', render_brief(document, 'maker'))
        self.assertIn(': reports/Q1  final.md\n',
                      render_brief(document, 'checker', {'maker': 'reports/Q1  final.md'}, ['maker']))

    def test_status_strips_terminal_control_characters(self):
        document = plan(assignment('maker', role='Maker\x1b[2J'), objective='Ship\x07 it')
        self.assertNotRegex(render_status(plan_status(document)), r'[\x00-\x09\x0b-\x1f\x7f]')
        self.assertEqual(printable('a\x1b]0;x\x07\n\tb\u202e'), 'a?]0;x?\n\tb?')


class StatusTests(unittest.TestCase):
    def test_waves_and_ready_follow_accepted_outputs(self):
        document = plan(assignment('a'), assignment('b'), assignment('c', depends_on=['a', 'b']))
        first = plan_status(document)
        self.assertEqual([[row['id'] for row in wave] for wave in first['waves']], [['a', 'b'], ['c']])
        self.assertEqual(first['send_next'], ['a', 'b'])
        partial = plan_status(document, ['a'])
        self.assertEqual(partial['send_next'], ['b'])
        self.assertEqual(partial['waves'][1][0]['state'], 'waiting')
        self.assertEqual(plan_status(document, ['a', 'b'])['send_next'], ['c'])
        done = plan_status(document, ['a', 'b', 'c'])
        self.assertTrue(done['complete'])
        self.assertIn('Every assignment is accepted', render_status(done))

    def test_a_sent_brief_is_not_sent_again_and_keeps_its_place(self):
        document = plan(assignment('a'), assignment('b'), assignment('c'), assignment('d', depends_on=['a']))
        status = plan_status(document, [], ['a', 'b'])
        self.assertEqual((status['sent'], status['send_next']), (['a', 'b'], ['c']))
        self.assertIn('Waiting for the output of: a, b', render_status(status))
        # Accepting one of them leaves the other out of the next round.
        after = plan_status(document, ['a'], ['a', 'b'])
        self.assertEqual((after['sent'], after['send_next']), (['b'], ['c', 'd']))
        document['budget'] = {'max_assignments': 4, 'max_parallel': 2, 'work_unit': 'step', 'total_work_units': 10,
                              'review_reserve': 1, 'max_correction_rounds': 1}
        capped = plan_status(document, ['a'], ['b'])
        self.assertEqual((capped['send_next'], capped['ready_later']), (['c'], ['d']))
        self.assertEqual(plan_status(document, ['a'], ['b', 'c'])['send_next'], [])
        for bad in (['absent'], ['d']):
            with self.subTest(sent=bad), self.assertRaises(RecordError):
                plan_status(document, [], bad)

    def test_a_budget_caps_what_is_sent_at_once(self):
        document = plan(assignment('a'), assignment('b'), assignment('c'), budget={
            'max_assignments': 3, 'max_parallel': 2, 'work_unit': 'step', 'total_work_units': 10, 'review_reserve': 1,
            'max_correction_rounds': 1})
        self.assertEqual(check_document('plan', document), [])
        status = plan_status(document)
        self.assertEqual((status['send_next'], status['ready_later']), (['a', 'b'], ['c']))
        self.assertIn('Also ready, over the limit of 2 at once: c', render_status(status))

    def test_each_note_fires_and_a_clean_plan_has_none(self):
        clean = plan(assignment('a'), assignment('b'))
        self.assertEqual(plan_notes(clean), [])
        cases = {
            'delegation_reason is blank': {**clean, 'delegation_reason': ' '},
            'the team route has one assignment': plan(assignment('a')),
            'evidence is blank': plan(assignment('a', evidence=' '), assignment('b')),
            'says read-only but': plan(assignment('a', writes=['x']), assignment('b', depends_on=['a'])),
            'looks open-ended': plan(assignment('a', access_scope='Full access to the repository.'), assignment('b')),
            'covers completion only': plan(assignment('a', stop_condition='Stop when done.'), assignment('b')),
            'repeats the task of a': plan(assignment('a', task='Same.'), assignment('b', task=' same. ')),
            'decide who checks it': plan(assignment('a', writes=['x'], access_scope='Write x.'), assignment('b')),
        }
        for expected, document in cases.items():
            with self.subTest(note=expected):
                notes = [item['note'] for item in plan_notes(document)]
                self.assertEqual(len(notes), 1, notes)
                self.assertIn(expected, notes[0])

    def test_scope_notes_leave_ordinary_wording_alone(self):
        for scope in ('Read-only for all files in the export.', 'Read and write src/import.py only.',
                      'No access to any other source.'):
            with self.subTest(scope=scope):
                document = plan(assignment('a', access_scope=scope), assignment('b'))
                self.assertEqual(plan_notes(document), [])


class SelectionTests(unittest.TestCase):
    def test_inputs_match_known_ids_even_when_an_id_holds_an_equals_sign(self):
        document = plan(assignment('a'), assignment('a=b'))
        self.assertEqual(parse_inputs(['a=b=out.csv', 'a=in.csv'], document, ['a', 'a=b']), {'a=b': 'out.csv', 'a': 'in.csv'})
        for bad in (['zz=x'], ['a='], ['a'], ['a=x', 'a=y']):
            with self.subTest(value=bad), self.assertRaises(RecordError):
                parse_inputs(bad, document, ['a', 'a=b'])
        with self.assertRaisesRegex(RecordError, 'also passed to --accepted'):
            parse_inputs(['a=x'], document, [])

    def test_selected_briefs_keep_wave_order_and_refuse_unknown_ids(self):
        document = plan(assignment('b', depends_on=['a']), assignment('a'))
        status = plan_status(document)
        self.assertEqual(select_briefs(document, status, ['b', 'a'], False), ['a', 'b'])
        self.assertEqual(select_briefs(document, status, [], False), ['a'])
        for bad in (['a', 'a'], ['absent']):
            with self.subTest(value=bad), self.assertRaises(RecordError):
                select_briefs(document, status, bad, False)

    def test_brief_file_names_are_portable(self):
        self.assertEqual(brief_file_name(1, '../../Etc Passwd'), '01-etc-passwd.md')
        self.assertEqual(brief_file_name(12, '\u7b56\u5212'), '12.md')
        self.assertLessEqual(len(brief_file_name(1, 'x' * 500)), 54)


class BoardTests(unittest.TestCase):
    def test_board_embeds_the_plan_as_inert_data(self):
        page = (ROOT / 'docs/board.html').read_text(encoding='utf-8')
        document = plan(assignment('a', task='</script><script>alert(1)</script><!--'), assignment('b'))
        rendered = render_board(document, ['a'], page, ['b'], {'a': 'x.md'})
        embedded = re.search(r'<script type="application/json" id="embedded-plan">(.*?)</script>', rendered, re.S)
        self.assertEqual(json.loads(embedded.group(1)), {'plan': document, 'accepted': ['a'], 'sent': ['b'], 'inputs': {'a': 'x.md'}})
        self.assertNotIn('alert(1)</script>', rendered)
        self.assertEqual(rendered.count('<script'), page.count('<script'))
        with self.assertRaises(RecordError):
            render_board(document, [], page.replace(BOARD_SLOT, ''))


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.plan = self.folder / 'plan.json'
        self.document = json.loads(STARTERS[0].read_text(encoding='utf-8'))
        self.plan.write_text(json.dumps(self.document), encoding='utf-8')

    def test_status_reads_as_text_and_as_json(self):
        text = cli('status', self.plan)
        self.assertEqual((text.returncode, text.stderr), (0, ''))
        self.assertIn('Send next: ', text.stdout)
        data = json.loads(cli('status', self.plan, '--json').stdout)
        self.assertTrue(data['ok'])
        self.assertEqual(data['notes'], [])

    def test_complete_partial_directory_and_refuse_changed_brief_before_writing(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        target = self.folder / 'partial'
        args = ('briefs', plan, '--accepted', 'checks', '--output-dir', target)
        self.assertEqual(cli(*args).returncode, 0)
        first, second = sorted(target.iterdir())
        before = first.read_bytes()
        first.unlink()
        self.assertNotEqual(cli(*args).returncode, 0)
        self.assertFalse(first.exists())
        restored = cli(*args, '--complete-dir')
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(first.read_bytes(), before)
        self.assertNotIn(second.name, restored.stdout)
        self.assertEqual(cli(*args, '--complete-dir').stdout, '')
        first.unlink()
        second.write_text('edited', encoding='utf-8')
        self.assertNotEqual(cli(*args, '--complete-dir').returncode, 0)
        self.assertFalse(first.exists())
        self.assertEqual(second.read_bytes(), b'edited')
        self.assertNotEqual(cli('briefs', plan, '--complete-dir').returncode, 0)

    def test_input_gate_checks_only_the_dependencies_of_chosen_roles(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        target = self.folder / 'ready'
        flags = ('briefs', plan, '--require-inputs')
        self.assertEqual(cli(*flags).returncode, 0)
        result = cli(*flags, '--accepted', 'checks', '--output-dir', target)
        self.assertEqual(result.returncode, 1)
        self.assertIn('checks', result.stderr)
        self.assertFalse(target.exists())
        self.assertNotEqual(cli(*flags, '--assignment', 'review').returncode, 0)
        saved = self.folder / 'progress.json'
        self.assertEqual(cli('status', plan, '--accepted', 'checks', '--input', 'checks=ready.md',
                             '--save-progress', saved).returncode, 0)
        ok = cli(*flags, '--resume', saved)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('ready.md', ok.stdout)
        self.assertNotIn('<add the path', ok.stdout)

    def test_compare_progress_without_listing_input_locations(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        before, after = self.folder / 'before.json', self.folder / 'after.json'
        self.assertEqual(cli('status', plan, '--accepted', 'checks', '--input', 'checks=original.md',
                             '--sent', 'build', '--save-progress', before).returncode, 0)
        change = cli('status', plan, '--resume', before, '--input', 'checks=updated.md',
                     '--accepted', 'build', '--input', 'build=code', '--sent', 'usage',
                     '--save-progress', after, '--compare-progress', before, '--json')
        self.assertEqual(change.returncode, 0, change.stderr)
        self.assertEqual(json.loads(change.stdout)['progress_changes'], {
            'newly_accepted': ['build'], 'no_longer_accepted': [],
            'newly_sent': ['usage'], 'no_longer_sent': ['build'],
            'inputs_added': ['build'], 'inputs_removed': [], 'inputs_changed': ['checks']})
        self.assertNotIn('.md', json.dumps(json.loads(change.stdout)['progress_changes']))
        text = cli('status', plan, '--resume', before, '--compare-progress', after, '--explain', 'review')
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn('No longer accepted: build', text.stdout)
        self.assertIn('Inputs removed: build', text.stdout)
        self.assertNotIn('original.md', text.stdout)
        self.assertIn('No progress changes.', cli('status', plan, '--resume', after,
                                                  '--compare-progress', after).stdout)
        target = self.folder / 'different.json'
        self.assertNotEqual(cli('status', self.plan, '--compare-progress', before,
                                '--save-progress', target).returncode, 0)
        self.assertFalse(target.exists())

    def test_reopen_saved_work_removes_dependent_dispatches_only(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        saved, next_file = self.folder / 'saved.json', self.folder / 'next.json'
        self.assertEqual(cli('status', plan, '--accepted', 'checks', '--accepted', 'build',
                             '--input', 'checks=rules', '--input', 'build=src', '--sent', 'usage',
                             '--save-progress', saved).returncode, 0)
        original = saved.read_bytes()
        flags = ['status', plan, '--resume', saved, '--json']
        one = json.loads(cli(*flags, '--invalidate', 'build').stdout)
        self.assertEqual((one['accepted'], one['sent'], one['withdrawn']), (['checks'], ['usage'], []))
        for extra in (['--invalidate', 'usage'], ['--invalidate', 'checks', '--invalidate', 'checks'],
                      ['--invalidate', 'checks', '--accepted', 'build'], ['--invalidate', 'build', '--sent', 'build']):
            self.assertNotEqual(cli(*flags, *extra, '--save-progress', next_file).returncode, 0)
            self.assertFalse(next_file.exists())
        result = cli(*flags, '--invalidate', 'checks', '--save-progress', next_file)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['invalidated'], ['build', 'checks'])
        self.assertEqual(data['withdrawn'], ['usage'])
        self.assertEqual(json.loads(next_file.read_text())['inputs'], {})
        self.assertEqual(json.loads(cli('status', plan, '--resume', next_file, '--json').stdout)['send_next'],
                         ['checks'])
        self.assertEqual(saved.read_bytes(), original)

    def test_progress_round_trip_and_advancing_the_plan(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        progress = self.folder / 'progress.json'
        flags = ['--accepted', 'checks', '--input', 'checks=notes.md', '--sent', 'build']
        save = cli('status', plan, *flags, '--save-progress', progress)
        self.assertEqual(save.returncode, 0, save.stderr)
        before = progress.read_bytes()
        self.assertEqual(cli('briefs', plan, '--resume', progress).stdout, cli('briefs', plan, *flags).stdout)
        self.assertIn('notes.md', cli('briefs', plan, '--resume', progress).stdout)
        after = cli('status', plan, '--resume', progress, '--accepted', 'build', '--json')
        self.assertEqual(json.loads(after.stdout)['sent'], [])
        self.assertNotEqual(cli('status', plan, '--save-progress', progress).returncode, 0)
        self.assertEqual(progress.read_bytes(), before)
        self.plan.write_bytes(plan.read_bytes() + b' ')
        target = self.folder / 'board.html'
        self.assertNotEqual(cli('board', self.plan, '--resume', progress, '--output', target).returncode, 0)
        self.assertFalse(target.exists())
        bad = json.loads(before)
        for sent in [['build', 'build'], ['checks'], [None], ['review']]:
            bad['sent'] = sent
            progress.write_text(json.dumps(bad), encoding='utf-8')
            self.assertNotEqual(cli('briefs', plan, '--resume', progress).returncode, 0)

    def test_resume_takes_an_acceptance_that_was_already_saved(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        saved = self.folder / 'saved.json'
        self.assertEqual(cli('status', plan, '--accepted', 'checks', '--input', 'checks=a.md',
                             '--save-progress', saved).returncode, 0)
        again = cli('briefs', plan, '--resume', saved, '--accepted', 'checks', '--accepted', 'build')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, cli('briefs', plan, '--resume', saved, '--accepted', 'build').stdout)
        self.assertNotEqual(cli('status', plan, '--resume', saved, '--accepted', 'build',
                                '--accepted', 'build').returncode, 0)
        self.assertNotEqual(cli('status', plan, '--resume', saved, '--invalidate', 'checks',
                                '--accepted', 'checks').returncode, 0)

    def test_strict_failure_says_that_progress_was_not_saved_and_why(self):
        self.document['assignments'][0]['brief']['stop_condition'] = 'Stop when done.'
        self.plan.write_text(json.dumps(self.document), encoding='utf-8')
        key, target = self.document['assignments'][0]['id'], self.folder / 'saved.json'
        result = cli('status', self.plan, '--strict', '--explain', key, '--save-progress', target)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(target.exists())
        self.assertIn('Progress was not saved', result.stderr)
        self.assertIn('stop_condition covers completion only', result.stdout)

    def test_readme_progress_commands_run_in_order(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        names = {'progress.json', 'later.json', 'revised.json'}
        ran = 0
        for line in readme.splitlines():
            words = line.split()
            if words[:2] != ['python3', 'scripts/team.py'] or not names & set(words):
                continue
            args = [self.folder / word if word in names else ROOT / word if word.startswith('templates/') else word
                    for word in words[2:]]
            result = cli(*args)
            self.assertEqual(result.returncode, 0, line + result.stderr)
            ran += 1
        self.assertEqual(ran, 6)
        self.assertEqual(json.loads((self.folder / 'revised.json').read_text(encoding='utf-8'))['accepted'], [])

    def test_explain_only_counts_remaining_dependencies(self):
        plan = ROOT / 'templates/plans/internal-tool.json'
        def detail(*args):
            result = cli('status', plan, '--explain', 'review', '--json', *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)['explanation']
        self.assertEqual(detail()['start_now'], ['checks'])
        point = detail('--accepted', 'checks', '--sent', 'build')
        self.assertEqual(point['missing'], ['build', 'usage'])
        self.assertEqual(point['in_flight'], ['build'])
        self.assertEqual(point['start_now'], ['usage'])
        self.assertNotEqual(cli('status', plan, '--explain', 'absent').returncode, 0)

    def test_strict_status_fails_on_a_note(self):
        self.document['assignments'][0]['brief']['stop_condition'] = 'Stop when done.'
        self.plan.write_text(json.dumps(self.document), encoding='utf-8')
        self.assertEqual(cli('status', self.plan).returncode, 0)
        self.assertEqual(cli('status', self.plan, '--strict').returncode, 1)
        strict = cli('status', self.plan, '--strict', '--json')
        self.assertEqual((strict.returncode, json.loads(strict.stdout)['ok']), (1, False))

    def test_brief_files_are_new_and_numbered_in_wave_order(self):
        out = self.folder / 'briefs'
        result = cli('briefs', self.plan, '--all', '--output-dir', out)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        written = sorted(out.iterdir())
        self.assertEqual(len(written), len(self.document['assignments']))
        self.assertTrue(written[0].name.startswith('01-'))
        self.assertNotIn(b'\r', written[0].read_bytes())
        written[0].write_text('edited', encoding='utf-8')
        again = cli('briefs', self.plan, '--all', '--output-dir', out)
        self.assertEqual(again.returncode, 1)
        self.assertIn('already exists', again.stderr)
        self.assertEqual(written[0].read_text(encoding='utf-8'), 'edited')

    def test_saving_the_ready_briefs_says_what_the_others_wait_for(self):
        rows = [row for wave in plan_status(self.document)['waves'] for row in wave]
        root = rows[0]['id']
        for accepted in ([], [root]):
            with self.subTest(accepted=accepted):
                flags = [flag for key in accepted for flag in ('--accepted', key)]
                result = cli('briefs', self.plan, '--output-dir', self.folder / f'briefs-{len(accepted)}', *flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                waiting = [(row['id'], [key for key in row['depends_on'] if key not in accepted]) for row in rows
                           if set(row['depends_on']) - set(accepted)]
                self.assertTrue(waiting)
                self.assertEqual(result.stderr.splitlines(),
                                 [f"Not saved: {key} waits until you accept {', '.join(needs)}"
                                  for key, needs in waiting])
        named = cli('briefs', self.plan, '--assignment', root, '--output-dir', self.folder / 'one')
        self.assertEqual((named.returncode, named.stderr), (0, ''))

    def test_failures_exit_1_with_a_reason_and_no_traceback(self):
        broken = copy.deepcopy(self.document)
        broken['assignments'][0]['depends_on'] = [broken['assignments'][0]['id']]
        looped = self.folder / 'looped.json'
        looped.write_text(json.dumps(broken), encoding='utf-8')
        not_json = self.folder / 'not.json'
        not_json.write_text('{', encoding='utf-8')
        first = self.document['assignments'][0]['id']
        last = plan_status(self.document)['waves'][-1][0]['id']
        for args, reason in (
                (('status', looped), 'does not conform'), (('status', not_json), 'could not be read'),
                (('status', self.folder / 'absent.json'), 'could not be read'),
                (('status', self.plan, '--accepted', 'absent'), ''), (('status', self.plan, '--accepted', last), ''),
                (('briefs', self.plan, '--input', 'absent=x'), 'ID=PATH'),
                (('briefs', self.plan, '--assignment', 'absent'), 'unique known IDs'),
                (('briefs', self.plan, '--assignment', first, '--output-dir', self.folder / 'no/such'), 'not be written'),
                (('board', self.plan, '--output', self.plan), 'not be written')):
            with self.subTest(args=args[:1] + args[2:]):
                result = cli(*args)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertTrue(result.stderr.startswith('FAIL '), result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_board_command_saves_one_page(self):
        output = self.folder / 'board.html'
        self.assertEqual(cli('board', self.plan, '--output', output).returncode, 0)
        self.assertIn('id="embedded-plan">{', output.read_text(encoding='utf-8'))

    def test_a_large_plan_that_passes_can_be_saved_as_a_board(self):
        self.document['assignments'][0]['brief']['task'] = '\u4efb' * 300_000
        self.plan.write_text(json.dumps(self.document, ensure_ascii=False), encoding='utf-8')
        result = cli('board', self.plan, '--output', self.folder / 'big.html')
        self.assertEqual((result.returncode, result.stderr), (0, ''))

    def test_text_that_is_not_utf_8_is_refused_before_any_brief_is_written(self):
        self.document['assignments'][-1]['brief']['task'] = 'x \ud83d y'
        self.plan.write_text(json.dumps(self.document), encoding='utf-8')
        out = self.folder / 'briefs'
        result = cli('briefs', self.plan, '--all', '--output-dir', out)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith('FAIL a brief holds'), result.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(cli('board', self.plan, '--output', self.folder / 'b.html').returncode, 0)

    def test_nothing_is_left_to_send_once_all_is_accepted(self):
        everything = [flag for item in self.document['assignments'] for flag in ('--accepted', item['id'])]
        result = cli('briefs', self.plan, *everything)
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertIn('no brief to send', result.stderr)
        roots = [row['id'] for row in plan_status(self.document)['waves'][0]]
        result = cli('briefs', self.plan, *[flag for key in roots for flag in ('--sent', key)])
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertIn('No new brief can start until you accept the output of: ' + ', '.join(roots), result.stderr)

    def test_following_the_waves_sends_each_brief_once(self):
        for path in STARTERS:
            document = json.loads(path.read_text(encoding='utf-8'))
            sent, accepted, rounds = [], [], []
            with self.subTest(plan=path.name):
                while not plan_status(document, accepted, sent)['complete']:
                    fresh = plan_status(document, accepted, sent)['send_next']
                    rounds += fresh
                    sent += fresh
                    accepted.append(next(key for key in sent if key not in accepted))
                self.assertEqual(sorted(rounds), sorted(item['id'] for item in document['assignments']))


if __name__ == '__main__':
    unittest.main()
