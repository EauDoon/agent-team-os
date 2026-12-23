#!/usr/bin/env python3
"""Check paired evaluation records and print descriptive totals only."""

import argparse
import html
import json
import math
import unicodedata
from pathlib import Path

try:
    from .author import write_new_text
    from .check import ROOT, load_json, load_json_snapshot, masked_diagnostics
    from .contracts import is_json_integer, violations
    from .version import add_version_flag, package_version
    from .workflows import RecordError, identity_key
except ImportError:
    from author import write_new_text
    from check import ROOT, load_json, load_json_snapshot, masked_diagnostics
    from contracts import is_json_integer, violations
    from version import add_version_flag, package_version
    from workflows import RecordError, identity_key

MAX_EXACT_INTEGER = 2 ** 53 - 1
GENERIC_ERROR = 'evaluation record is invalid or unreadable'


def duration_total(rows: list[dict]) -> float:
    """Reject aggregate overflow even when every input measurement is finite."""
    try:
        total = math.fsum(row['duration_seconds'] for row in rows)
    except (OverflowError, ValueError) as exc:
        raise RecordError('duration total is not representable as a finite number') from exc
    if not math.isfinite(total):
        raise RecordError('duration total must be finite')
    return total


def summarize(run: object, suite: dict, *, schema_root: Path = ROOT) -> dict:
    schema = load_json(schema_root / 'evals/run.schema.json')
    errors = violations(run, schema)
    if errors:
        raise RecordError('evaluation record does not match its schema', masked_diagnostics(errors, schema))
    if not run['runner'].strip() or not run['reviewer'].strip():
        raise RecordError('runner and reviewer must not be blank')
    if identity_key(run['runner']) == identity_key(run['reviewer']):
        raise RecordError('runner and independent reviewer must be distinct')
    if run['suite_version'] != suite['suite_version']:
        raise RecordError('suite version differs from supplied suite')
    expected = {task['id']: len(task['acceptance']) for task in suite['tasks']}
    rows = {}
    for row in run['records']:
        key = (row['task_id'], row['arm'])
        if key in rows:
            raise RecordError('duplicate task and arm record')
        if row['task_id'] not in expected or len(row['checks']) != expected[row['task_id']]:
            raise RecordError('unknown task or wrong acceptance check count')
        rows[key] = row
    if set(rows) != {(task, arm) for task in expected for arm in ('solo', 'current')}:
        raise RecordError('every suite task needs both arms; missing runs cannot be dropped')
    for task in expected:
        solo, current = rows[(task, 'solo')], rows[(task, 'current')]
        for field in ('prompt_revision', 'evidence_revision'):
            if solo[field] != current[field]:
                raise RecordError('paired arms must use identical prompt and evidence revisions')
    totals = {}
    for arm in ('solo', 'current'):
        selected = [row for row in rows.values() if row['arm'] == arm]
        checks = [check for row in selected for check in row['checks']]
        if not all(is_json_integer(row['tokens']) for row in selected):
            raise RecordError('token count must be an integer')
        tokens = sum(int(row['tokens']) for row in selected)
        if tokens > MAX_EXACT_INTEGER:
            raise RecordError('token total exceeds the interoperable JSON integer limit')
        totals[arm] = {
            'tasks': len(selected), 'passed': checks.count('pass'),
            'failed': checks.count('fail'), 'unverified': checks.count('unverified'),
            'tokens': tokens,
            'duration_seconds': duration_total(selected),
        }
    task_details = []
    review_queue = []
    for task in suite['tasks']:
        solo, current = rows[(task['id'], 'solo')], rows[(task['id'], 'current')]
        for index, criterion in enumerate(task['acceptance']):
            previous, observed = solo['checks'][index], current['checks'][index]
            if observed == 'unverified' or (previous == 'pass' and observed == 'fail'):
                review_queue.append({'task_id': task['id'], 'criterion': criterion,
                                     'solo': previous, 'current': observed})
        change = {'tokens': int(current['tokens']) - int(solo['tokens']),
                  'duration_seconds': current['duration_seconds'] - solo['duration_seconds']}
        task_details.append({
            'usage_change': change,
            'task_id': task['id'],
            'checks': [{'criterion': criterion, 'solo': solo['checks'][index], 'current': current['checks'][index]}
                       for index, criterion in enumerate(task['acceptance'])],
            'passed_check_difference_current_minus_solo': current['checks'].count('pass') - solo['checks'].count('pass'),
            'prompt_revision': solo['prompt_revision'], 'evidence_revision': solo['evidence_revision'],
            'output_revisions': {'solo': solo['output_revision'], 'current': current['output_revision']},
        })
    increases = {}
    for unit in ('tokens', 'duration_seconds'):
        ranked = sorted(task_details, key=lambda task: task['usage_change'][unit], reverse=True)
        increases[unit] = [task['task_id'] for task in ranked if task['usage_change'][unit] > 0]
    return {'status': run['status'], 'arms': totals,
            'review_queue': review_queue, 'usage_increases': increases,
            'tasks': task_details,
            'passed_check_difference_current_minus_solo': totals['current']['passed'] - totals['solo']['passed'],
            'interpretation': 'Descriptive totals for this supplied run only. No general superiority or causal claim.'}


def markdown_cell(value: object) -> str:
    text = str(value)
    text = ''.join(' ' if char in '\r\n\t' else
                   f'\\u{ord(char):04x}' if char in '\u2028\u2029' or unicodedata.category(char).startswith('C') else char
                   for char in text)
    text = html.escape(text, quote=False)
    return ''.join('\\' + char if char in '\\|`*_[]()!#' else char for char in text)


def markdown_report(summary: dict) -> str:
    lines = ['# Paired evaluation report', '', 'Status: ' + markdown_cell(summary['status']), '',
             summary['interpretation'], '', '| Arm | Passed | Failed | Unverified | Tokens | Seconds |',
             '| --- | --- | --- | --- | --- | --- |']
    if 'lost_passes' in summary:
        lines[4:4] = ['Previously passing checks lost: ' + str(len(summary['lost_passes'])), '']
    for arm in ('solo', 'current'):
        totals = summary['arms'][arm]
        lines.append('| ' + ' | '.join(markdown_cell(value) for value in [arm, totals['passed'], totals['failed'],
                     totals['unverified'], totals['tokens'], totals['duration_seconds']]) + ' |')
    lines.extend(['', '## Changes to review', ''])
    for item in summary['review_queue']:
        lines.append('- ' + markdown_cell(item['task_id']) + ' | ' + markdown_cell(item['criterion'])
                     + ' | ' + item['solo'] + ' to ' + item['current'])
    if not summary['review_queue']:
        lines.append('No pass-to-fail changes or unverified current checks.')
    lines.extend(['', '## Task usage', '', 'Current minus solo, ranked separately for each resource.', ''])
    for unit, label in [('tokens', 'Extra tokens'), ('duration_seconds', 'Extra seconds')]:
        ids = summary['usage_increases'][unit]
        lines.append('- ' + label + ' in descending order | ' + (', '.join(map(markdown_cell, ids)) or 'none'))
    lines.extend(['', '| Task | Token change | Seconds change |', '| --- | --- | --- |'])
    for task in summary['tasks']:
        change = task['usage_change']
        lines.append('| ' + ' | '.join(markdown_cell(value) for value in
                     [task['task_id'], change['tokens'], change['duration_seconds']]) + ' |')
    lines.extend(['', '## All checks', '', '| Task | Acceptance criterion | Solo | Current |', '| --- | --- | --- | --- |'])
    for task in summary['tasks']:
        for check in task['checks']:
            lines.append('| ' + ' | '.join(markdown_cell(value) for value in
                         [task['task_id'], check['criterion'], check['solo'], check['current']]) + ' |')
    lines.extend(['', 'Input SHA-256: ' + summary['input_sha256'],
                  'Suite SHA-256: ' + summary['suite_sha256'],
                  'Package version: ' + markdown_cell(summary['package_version']), ''])
    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_version_flag(parser)
    parser.add_argument('file', type=Path)
    parser.add_argument('--format', choices=['json', 'markdown'], default='json')
    parser.add_argument('--require-no-regressions', action='store_true',
                        help='exit 1 if a solo pass is now failed or unverified, retaining the report')
    parser.add_argument('--output', type=Path, help='new output file; never replace existing work')
    args = parser.parse_args()
    try:
        run, input_digest = load_json_snapshot(args.file)
        suite, suite_digest = load_json_snapshot(ROOT / 'evals/tasks.json')
        result = summarize(run, suite)
        result.update(input_sha256=input_digest, suite_sha256=suite_digest,
                      package_version=package_version(ROOT))
        if args.require_no_regressions:
            result['lost_passes'] = [row for row in result['review_queue'] if row['solo'] == 'pass']
        ok = not result.get('lost_passes')
        rendered = markdown_report(result) if args.format == 'markdown' else json.dumps({'ok': ok, **result}, indent=2, allow_nan=False)
        if args.output is not None:
            write_new_text(args.output, rendered + ('\n' if not rendered.endswith('\n') else ''))
    except RecordError as exc:
        # The reason is fixed text and schema diagnostics have undeclared keys
        # masked, so no source value, unknown field name or path is printed.
        print(json.dumps({'ok': False, 'error': GENERIC_ERROR, **exc.details()}, allow_nan=False))
        return 1
    except (OSError, ValueError, OverflowError, RecursionError):
        print(json.dumps({'ok': False, 'error': GENERIC_ERROR}, allow_nan=False))
        return 1
    receipt = {'ok': ok, 'format': args.format}
    if args.require_no_regressions:
        receipt['lost_passes'] = len(result['lost_passes'])
    print(json.dumps(receipt) if args.output is not None else rendered)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
