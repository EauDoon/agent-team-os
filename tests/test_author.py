import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.author import brief_from_plan, compose_brief, compose_message, write_new_json

ROOT = Path(__file__).resolve().parents[1]


class AuthorTests(unittest.TestCase):
    def test_unavailable_hard_links_publish_no_partial_record(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'brief.json'
            with patch('scripts.author.os.link', side_effect=OSError('hard links unavailable')):
                with self.assertRaises(OSError):
                    write_new_json(target, self.brief())
            self.assertEqual(list(Path(directory).iterdir()), [])
            target.write_bytes(b'existing record')
            with patch('scripts.author.os.link', side_effect=OSError('hard links unavailable')):
                with self.assertRaises(OSError):
                    write_new_json(target, self.brief())
            self.assertEqual(target.read_bytes(), b'existing record')
            self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_extract_plan_brief_preserves_prohibitions_and_does_not_alias(self):
        plan = json.loads((ROOT / 'templates/routing-plan.json').read_text())
        plan['assignments'][1]['brief']['prohibited_actions'] = ['No external writes.']
        brief = brief_from_plan(plan, 'build')
        self.assertEqual(brief, plan['assignments'][1]['brief'])
        brief['prohibited_actions'].append('Other restriction.')
        self.assertEqual(len(plan['assignments'][1]['brief']['prohibited_actions']), 1)
        with self.assertRaises(ValueError):
            brief_from_plan(plan, 'missing')
        plan['assignments'][0]['depends_on'] = ['review']
        with self.assertRaises(ValueError):
            brief_from_plan(plan, 'build')

    def test_plan_brief_cli_is_checked_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'brief.json'
            command = [sys.executable, 'scripts/author.py', 'plan-brief', 'templates/routing-plan.json',
                       '--assignment', 'build', '--output', str(output)]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            original = output.read_bytes()
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(output.read_bytes(), original)

    def test_message_composition_keeps_explicit_version_and_copied_scope(self):
        payload = {'role_brief': self.brief()}
        message = compose_message('handoff', 'agent-team-connect/v0.2', 'owner', 'maker', 'm1', 'task1', payload)
        payload['role_brief']['access_scope'] = 'changed after composition'
        self.assertEqual(message['payload']['role_brief']['access_scope'], 'Supplied files only.')
        with self.assertRaises(ValueError):
            compose_message('handoff', 'agent-team-connect/v0.1', 'owner', 'maker', 'm1', 'task1', payload)
        with self.assertRaises(ValueError):
            compose_message('response', 'agent-team-connect/v0.2', 'owner', 'maker', 'm1', 'task1',
                            {'accepted': False, 'refusal_reason': ' ', 'next_step': 'Clarify scope.'})

    def test_actual_message_authoring_and_invalid_handoff_does_not_write(self):
        with tempfile.TemporaryDirectory() as directory:
            brief = Path(directory) / 'brief.json'
            write_new_json(brief, self.brief())
            for index, kind in enumerate(('handoff', 'refusal')):
                target = Path(directory) / f'{kind}.json'
                flags = ['--brief', str(brief)] if kind == 'handoff' else ['--reason', 'Outside scope.', '--next-step', 'Request scoped approval.']
                entry = ['scripts/author.py'] if index == 0 else ['-m', 'scripts.author']
                command = [sys.executable, *entry, kind, '--version', 'agent-team-connect/v0.2',
                           '--from', 'owner', '--to', 'maker', '--message-id', 'm1', '--correlation-id', 'task1',
                           '--output', str(target), *flags]
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(target.read_text())['connect_version'], 'agent-team-connect/v0.2')
            brief.write_text('{}')
            missing = Path(directory) / 'invalid-handoff.json'
            command = [sys.executable, 'scripts/author.py', 'handoff', '--version', 'agent-team-connect/v0.2',
                       '--from', 'owner', '--to', 'maker', '--message-id', 'm1', '--correlation-id', 'task1',
                       '--brief', str(brief), '--output', str(missing)]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1)
            self.assertFalse(missing.exists())

    def test_the_authoring_guide_works_from_top_to_bottom(self):
        guide = (ROOT / 'docs/authoring.md').read_text(encoding='utf-8')
        lines = [line for block in re.findall(r'```sh\n(.*?)```', guide, re.S) for line in block.splitlines()]
        self.assertGreater(len(lines), 10)
        with tempfile.TemporaryDirectory() as directory:
            for folder in ('scripts', 'schemas', 'templates'):
                shutil.copytree(ROOT / folder, Path(directory) / folder, ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copy2(ROOT / 'VERSION', directory)
            for line in lines:
                words = shlex.split(line)
                with self.subTest(command=line):
                    if words[0] == 'mkdir':
                        (Path(directory) / words[1]).mkdir()
                        continue
                    self.assertEqual(words[0], 'python3')
                    result = subprocess.run([sys.executable, *words[1:]], cwd=directory, capture_output=True,
                                            text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def brief(self):
        return compose_brief('Maker', 'Supplied files only.', 'Build a fictional tool.',
                             'Supplied requirements.', 'Tool and acceptance checks.',
                             'Stop after acceptance checks or a scope gap.')

    def test_blank_field_is_not_authored(self):
        with self.assertRaises(ValueError):
            compose_brief('Maker', ' ', 'task', 'evidence', 'output', 'stop')

    def test_complete_brief_and_exclusive_write(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'brief.json'
            write_new_json(target, self.brief())
            original = target.read_bytes()
            self.assertEqual(json.loads(original), self.brief())
            with self.assertRaises(FileExistsError):
                write_new_json(target, {'replacement': True})
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()), ['brief.json'])

    def test_actual_author_cli_and_no_overwrite_in_both_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            for index, entry in enumerate([['scripts/author.py'], ['-m', 'scripts.author']]):
                target = Path(directory) / f'brief-{index}.json'
                command = [sys.executable, *entry, 'brief', '--role', 'Maker', '--scope', 'Supplied files.',
                           '--task', 'Build the fictional tool.', '--evidence', 'Supplied requirements.',
                           '--deliver', 'Tool and acceptance checks.', '--stop', 'Acceptance or gap.', '--output', str(target)]
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(json.loads(result.stdout)['ok'])
                before = target.read_bytes()
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, '')
                self.assertEqual(target.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
