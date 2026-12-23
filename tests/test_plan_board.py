"""Hold the board page to the Python tools and to its offline promise."""

import json
import random
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.check import check_document
from scripts.sync_skill import BUNDLED, SKILL, STARTERS, stale, sync
from scripts.team import plan_status, render_brief

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / 'docs/board.html').read_text(encoding='utf-8')
NODE = shutil.which('node')
RUNNER = r"""
const cases = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
const out = cases.plans.map(({plan, accepted, sent, inputs}) => {
  const errors = PlanCore.check(plan, cases.schema);
  if (errors.length) return {errors};
  const {waves, ready, next, later} = PlanCore.readiness(plan, accepted, sent);
  return {errors, waves, ready, next, later, notes: PlanCore.notes(plan),
    briefs: plan.assignments.map(item => PlanCore.render(plan, item.id, inputs, accepted))};
});
process.stdout.write(JSON.stringify(out));
"""
WORDS = ['a', 'b', 'A', 'src', 'SRC/x', 'src/x/y', '/src/', 'src\\x', '..', '', 'caf\u00e9', 'cafe\u0301', 'stra\u00dfe',
         'STRASSE', 'x`y', 'two  words', ' pad ', 'line\nbreak', '__proto__', 'constructor', '\u0130', '\u03c3', '\u03c2',
         '\ufb01', 'fi', '\U0001f600', '\ufffd', '\u1e9e', 'ss', '\u0131', 'i']
TEXTS = ['Read-only: the file.', 'Read-only. Write src.', 'Full access.', 'as needed', 'Stop when done.', 'done', ' ',
         'Stop when the table is full.', '\u4efb\u610fwhatever\u5185\u5bb9', '\u53earead-only\u6587\u4ef6', 'a\u017f needed',
         'two  spaces\tand tab', 'Same task', 'same  TASK', 'multi\n\nline', '\u00a0', '', '# Heading', '\u2028x']


def fuzzed_plan(rng):
    names = rng.sample(WORDS, rng.randint(1, 5))
    if rng.random() < .1:
        names.append(names[0])
    items = []
    for index, name in enumerate(names):
        earlier = names[:index] if rng.random() < .9 else names + ['absent']
        brief = {field: rng.choice(TEXTS) if rng.random() < .3 else f'{field} {index} is specific.'
                 for field in ('role', 'access_scope', 'task', 'evidence', 'output_contract', 'stop_condition')}
        if rng.random() < .3:
            brief['prohibited_actions'] = rng.sample(['Send mail', 'Delete\nfiles', 'Buy'], rng.randint(0, 3))
        items.append({'id': name, 'output': f'out-{index}' if rng.random() < .95 else 'out-0',
                      'depends_on': rng.sample(earlier, rng.randint(0, min(2, len(earlier)))),
                      'write_resources': rng.sample(WORDS, rng.choice([0, 0, 1, 1, 2])), 'brief': brief})
    document = {'plan_version': 'agent-team-plan/v0.1', 'objective': rng.choice(TEXTS), 'completion_test': 'It runs.',
                'route': rng.choice(['team', 'team', 'team', 'solo']), 'delegation_reason': 'Why.', 'assignments': items}
    if rng.random() < .3:
        document['budget'] = {'max_assignments': rng.randint(0, 6), 'max_parallel': rng.randint(1, 3),
                              'work_unit': 'unit',
                              'total_work_units': rng.randint(1, 5), 'review_reserve': rng.randint(0, 3),
                              'max_correction_rounds': rng.randint(0, 2)}
    if rng.random() < .1:
        target = rng.choice([document, rng.choice(items), rng.choice(items)['brief']])
        key = rng.choice(list(target))
        change = rng.choice(['drop', 'extra', None, 3, 1.5, True, [], {}, 'text', ['x', 'x']])
        if change == 'drop':
            del target[key]
        elif change == 'extra':
            target['extra'] = 1
        else:
            target[key] = change
    return document


def expected(document, accepted, sent, inputs):
    errors = check_document('plan', document)
    if errors:
        return {'errors': errors}
    status = plan_status(document, accepted, sent)
    ready = sorted(row['id'] for wave in status['waves'] for row in wave if row['state'] == 'ready')
    return {'errors': [], 'waves': [[row['id'] for row in wave] for wave in status['waves']], 'ready': ready,
            'next': status['send_next'], 'later': status['ready_later'], 'notes': status['notes'],
            'briefs': [render_brief(document, item['id'], inputs, accepted) for item in document['assignments']]}


class PlanCoreParityTests(unittest.TestCase):
    @unittest.skipUnless(NODE, 'node is unavailable')
    def test_the_page_and_the_tools_agree_on_every_plan(self):
        rng = random.Random(20261223)
        cases = [{'plan': json.loads(path.read_text(encoding='utf-8')), 'accepted': [], 'sent': [], 'inputs': {}}
                 for path in [ROOT / relative for _, relative in STARTERS]]
        while len(cases) < 1500:
            document = fuzzed_plan(rng)
            accepted, sent, inputs = [], [], {}
            if not check_document('plan', document):
                for wave in plan_status(document)['waves']:
                    for row in wave:
                        if set(row['depends_on']) <= set(accepted) and rng.random() < .4:
                            accepted.append(row['id'])
                            inputs[row['id']] = rng.choice(['out/file.csv', ' ', 'two\nlines', ' Q1  final.md'])
                opened = plan_status(document, accepted)
                sent = [key for key in opened['send_next'] + accepted if rng.random() < .4]
            cases.append({'plan': document, 'accepted': accepted, 'sent': sent, 'inputs': inputs})
        core = re.search(r'<script id="plan-core">(.*?)</script>', PAGE, re.S).group(1)
        schema = json.loads((ROOT / 'schemas/routing-plan.schema.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            script, data = Path(directory) / 'core.js', Path(directory) / 'cases.json'
            script.write_text(core + RUNNER, encoding='utf-8')
            data.write_text(json.dumps({'plans': cases, 'schema': schema}), encoding='utf-8')
            result = subprocess.run([NODE, str(script), str(data)], capture_output=True, text=True, encoding='utf-8',
                                    timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        wanted = [expected(**{'document' if key == 'plan' else key: value for key, value in case.items()})
                  for case in cases]
        for case, left, right in zip(cases, actual, wanted, strict=True):
            self.assertEqual(left, right, json.dumps(case))
        # Both outcomes must be common, or agreement proves little.
        failing = sum(bool(item['errors']) for item in wanted)
        self.assertGreater(failing, 200)
        self.assertGreater(len(wanted) - failing, 200)


class BoardPageTests(unittest.TestCase):
    def test_page_loads_nothing_from_the_network(self):
        self.assertIsNone(re.search(r'(?:src|srcset|poster|data)\s*=\s*["\']?(?:https?:)?//', PAGE))
        self.assertIsNone(re.search(r'<link\b[^>]*href=["\'](?!data:)', PAGE))
        self.assertIsNone(re.search(r'url\(\s*["\']?(?:https?:)?//|@import', PAGE))
        self.assertIsNone(re.search(r'\bfetch\(|XMLHttpRequest|WebSocket|sendBeacon|EventSource|\bimport\(', PAGE))

    def test_imported_text_never_becomes_markup(self):
        self.assertIsNone(re.search(r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function', PAGE))


class GeneratedCopyTests(unittest.TestCase):
    def test_shipped_copies_are_current(self):
        self.assertEqual(stale(ROOT), [])

    def test_a_stale_copy_is_named_and_refreshed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in BUNDLED:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / relative, root / relative)
            sync(root)
            self.assertEqual(stale(root), [])
            (root / SKILL / 'scripts/team.py').write_text('edited', encoding='utf-8')
            (root / SKILL / 'VERSION').unlink()
            self.assertEqual(stale(root), [f'{SKILL}/VERSION', f'{SKILL}/scripts/team.py'])
            starter = root / STARTERS[0][1]
            starter.write_text(starter.read_text(encoding='utf-8').replace('"team"', '"solo"'), encoding='utf-8')
            self.assertIn('docs/board.html', stale(root))
            sync(root)
            self.assertEqual(stale(root), [])
            self.assertIn('"route":"solo"', (root / 'docs/board.html').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
