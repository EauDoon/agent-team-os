#!/usr/bin/env python3
"""Replay a pinned, bounded planning evidence file without a database."""

import argparse
from collections import Counter
from copy import deepcopy
from functools import lru_cache
import hashlib
import hmac
from io import BytesIO
import zipfile
import json
from pathlib import Path
import re

if __package__:
    from .check import ROOT, load_json, parse_json_bytes, read_json_bytes
    from .inspect_records import downstream, inspect_plan
    from .planning_model import MAX_CALENDAR_WAVE, forecast, planning_roles
    from .version import add_version_flag
    from .workflows import RecordError
else:
    from check import ROOT, load_json, parse_json_bytes, read_json_bytes
    from inspect_records import downstream, inspect_plan
    from planning_model import MAX_CALENDAR_WAVE, forecast, planning_roles
    from version import add_version_flag
    from workflows import RecordError


FORMAT = 'agent-team-planning-handoff/v1'
TRANSFER_FORMAT = 'agent-team-planning-handoff/v2'
RECALL_FORMAT = 'agent-team-planning-handoff/v3'
MAX_FRAMES = 16
DECISIONS = frozenset('init fork effort workers staff outage remove-outage deadline clear-deadline '
                      'accept retract depend open resolve restore observe amend'.split())
OBSERVED = ('through_wave', 'spent', 'remaining', 'baseline_effort', 'earliest_completion',
            'completed_by_wave', 'completed_wave', 'needs_recheck')
SUMMARY = ('through_wave', 'scheduled_finish', 'complete_forecast', 'observed_worker_waves',
           'remaining_worker_waves')
ROW = ('status', 'segments', 'finish', 'remaining_effort', 'expected_variance', 'accepted_wave',
       'late_by', 'late_by_min', 'late_by_max')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def demand(valid):
    if not valid:
        raise RecordError('invalid portable planning evidence')


def fields(value, keys):
    demand(isinstance(value, dict) and set(value) == set(keys))


def integer(value, lo, hi):
    demand(type(value) is int and lo <= value <= hi)
    return value


def optional(value, lo, hi):
    return None if value is None else integer(value, lo, hi)


def result_view(report):
    return {**{key: report[key] for key in SUMMARY},
            'tasks': [{key: row[key] for key in ROW} for _, row in sorted(report['assignments'].items())]}


def ordered_tasks_roles(state):
    tasks = sorted(state['plan']['assignments'], key=lambda item: item['id'])
    roles = planning_roles(state)
    return tasks, roles


def alias_map(state):
    tasks, roles = ordered_tasks_roles(state)
    return {'tasks': [{'task': i, 'assignment': task['id']} for i, task in enumerate(tasks, 1)],
            'roles': [{'role': i, 'label': role} for i, role in enumerate(roles, 1)]}


def project(state):
    tasks, roles = ordered_tasks_roles(state)
    ids = {task['id']: i for i, task in enumerate(tasks, 1)}
    role_ids = {name: i for i, name in enumerate(roles, 1)}
    holds = [row['assignment'] for row in state['exceptions'].values() if row['status'] == 'open']
    active = {task['brief']['role'] for task in tasks}
    inputs = {'through_wave': state.get('through_wave', 0), 'workers': int(state['workers']),
              'roles': [{'cap': state['role_caps'].get(role), 'outages': state['outages'].get(role, [])}
                       if role in active else {'cap': None, 'outages': []} for role in roles], 'tasks': []}
    for task in tasks:
        key = task['id']
        observation = state.get('observations', {}).get(key)
        inputs['tasks'].append({
            'role': role_ids[task['brief']['role']], 'depends_on': sorted(ids[parent] for parent in task['depends_on']),
            'effort': state['efforts'].get(key, 1), 'due': state['deadlines'].get(key),
            'accepted': key in state['accepted'], 'accepted_wave': state.get('accepted_wave', {}).get(key),
            'open_exceptions': holds.count(key),
            'observed': None if observation is None else {k: observation[k] for k in OBSERVED}})
    return inputs


@lru_cache(maxsize=1)
def local_brief():
    # Only reviewed local template structure enters the synthetic routing plan.
    return load_json(ROOT / 'templates/routing-plan.json')['assignments'][0]['brief']


def checked_observation(row, cutoff, accepted):
    if row is None:
        return
    fields(row, OBSERVED)
    end = integer(row['through_wave'], 1, cutoff)
    spent = integer(row['spent'], 0, end)
    remaining = integer(row['remaining'], 0, 64)
    integer(row['baseline_effort'], 1, 64)
    demand(type(row['needs_recheck']) is bool)
    demand(not accepted or (remaining == 0 and not row['needs_recheck']))
    if remaining == 0:
        demand(spent > 0)
        first = integer(row['earliest_completion'], spent, end)
        last = integer(row['completed_by_wave'], first, end)
        optional(row['completed_wave'], first, last)
    else:
        demand(all(row[k] is None for k in ('earliest_completion', 'completed_by_wave', 'completed_wave')))


def replay(inputs, *, transferred_roles=False):
    fields(inputs, ('through_wave', 'workers', 'roles', 'tasks'))
    cutoff = integer(inputs['through_wave'], 0, MAX_CALENDAR_WAVE)
    workers = integer(inputs['workers'], 1, 64)
    roles, tasks = inputs['roles'], inputs['tasks']
    demand(isinstance(tasks, list) and 1 <= len(tasks) <= 64)
    demand(isinstance(roles, list) and 1 <= len(roles) <= len(tasks))
    plan = {'plan_version': 'agent-team-plan/v0.1', 'objective': 'Local forecast replay',
            'completion_test': 'Review forecast evidence', 'route': 'team',
            'delegation_reason': 'Model dependencies', 'assignments': []}
    state = {'plan': plan, 'workers': workers, 'role_caps': {}, 'outages': {}, 'deadlines': {},
             'efforts': {}, 'accepted': [], 'exceptions': {}, 'observations': {},
             'through_wave': cutoff, 'accepted_wave': {}}
    count_outages = 0
    for i, role in enumerate(roles, 1):
        fields(role, ('cap', 'outages'))
        name = f'R{i:02d}'
        cap = optional(role['cap'], 0, 64)
        if cap is not None:
            state['role_caps'][name] = cap
        windows = role['outages']
        demand(isinstance(windows, list))
        count_outages += len(windows)
        demand(count_outages <= 64)
        previous = 0
        for span in windows:
            demand(isinstance(span, list) and len(span) == 2)
            first = integer(span[0], previous + 1, MAX_CALENDAR_WAVE)
            previous = integer(span[1], first, min(MAX_CALENDAR_WAVE, first + 4095))
        state['outages'][name] = windows
    role_use = set()
    for i, task in enumerate(tasks, 1):
        fields(task, ('role', 'depends_on', 'effort', 'due', 'accepted', 'accepted_wave', 'open_exceptions', 'observed'))
        key = f'T{i:02d}'
        role = integer(task['role'], 1, len(roles))
        role_use.add(role)
        parents = task['depends_on']
        demand(isinstance(parents, list) and len(parents) < len(tasks))
        for parent in parents:
            integer(parent, 1, len(tasks))
        demand(i not in parents and parents == sorted(set(parents)))
        plan['assignments'].append({'id': key, 'output': key, 'write_resources': [],
                                    'depends_on': [f'T{parent:02d}' for parent in parents],
                                    'brief': {**local_brief(), 'role': f'R{role:02d}'}})
        state['efforts'][key] = integer(task['effort'], 1, 64)
        due = optional(task['due'], 1, MAX_CALENDAR_WAVE)
        if due is not None:
            state['deadlines'][key] = due
        accepted = task['accepted']
        demand(type(accepted) is bool)
        if accepted:
            state['accepted'].append(key)
        wave = optional(task['accepted_wave'], 1, cutoff)
        if wave is not None:
            demand(accepted)
            state['accepted_wave'][key] = wave
        holds = integer(task['open_exceptions'], 0, 256 - len(state['exceptions']))
        demand(not (holds and accepted))
        for number in range(holds):
            state['exceptions'][f'{key}-{number}'] = {'assignment': key, 'status': 'open'}
        observation = task['observed']
        checked_observation(observation, cutoff, accepted)
        if observation is not None:
            if accepted:
                demand(wave is not None and wave >= observation['through_wave'])
            state['observations'][key] = observation
    if transferred_roles:
        for i, role in enumerate(roles, 1):
            demand(i in role_use or role == {'cap': None, 'outages': []})
    else:
        demand(len(role_use) == len(roles))
    inspect_plan(plan, state['accepted'])
    for task in plan['assignments']:
        key = task['id']
        observation = state['observations'].get(key)
        if observation and not observation['needs_recheck']:
            demand(all(parent in state['accepted'] for parent in task['depends_on']))
        if key in state['accepted_wave']:
            demand(all(state['accepted_wave'].get(parent, 0) <= state['accepted_wave'][key]
                       for parent in task['depends_on']))
    return result_view(forecast(state))


def verify_transfer(before, after, prior_forecast):
    """Check the exposed change when a transfer is bracketed by two frames."""
    demand(before['workers'] == after['workers'] and before['through_wave'] == after['through_wave'])
    old_roles = {row['role'] for row in before['tasks']}
    new_roles = {row['role'] for row in after['tasks']}
    for role in old_roles & new_roles:
        demand(before['roles'][role - 1] == after['roles'][role - 1])
    moved = 0
    for index, (left, right) in enumerate(zip(before['tasks'], after['tasks'])):
        demand({**left, 'role': right['role']} == right)
        if left['role'] == right['role']:
            continue
        moved += 1
        observation = left['observed']
        demand(observation is not None and observation['through_wave'] == before['through_wave']
               and observation['spent'] > 0 and observation['remaining'] > 0
               and not observation['needs_recheck'] and not left['accepted'])
        demand(prior_forecast['tasks'][index]['status'] in ('scheduled', 'unstaffed'))
        demand(after['roles'][right['role'] - 1]['cap'] != 0)
    demand(moved == 1)


def verify_recall(before, after, roots):
    tasks = after['tasks']
    demand(isinstance(roots, list) and 2 <= len(roots) <= len(tasks))
    for root in roots:
        integer(root, 1, len(tasks))
    demand(roots == sorted(set(roots)))
    graph = dict(enumerate(tasks, 1))
    children = {key for key, task in graph.items() if set(task['depends_on']).intersection(roots)}
    descendants = downstream(graph, children)
    demand(set(roots).isdisjoint(descendants))
    affected = set(roots) | descendants
    for key in affected:
        task = tasks[key - 1]
        demand(not task['accepted'] and task['accepted_wave'] is None)
        demand(task['observed'] is None or task['observed']['needs_recheck'])
    for root in roots:
        row = tasks[root - 1]['observed']
        demand(row is not None and row['remaining'] == 0)
    if before is not None:
        demand(all(before['tasks'][key - 1]['accepted'] for key in roots))
        expected = deepcopy(before)
        for key in affected:
            task = expected['tasks'][key - 1]
            task.update(accepted=False, accepted_wave=None)
            if task['observed'] is not None:
                task['observed']['needs_recheck'] = True
        demand(expected == after)


def verify_document(document, *, previous=None):
    fields(document, ('format', 'frames'))
    demand(document['format'] in (FORMAT, TRANSFER_FORMAT, RECALL_FORMAT))
    transferred_roles = document['format'] != FORMAT
    decisions = DECISIONS | {'transfer-role'} if transferred_roles else DECISIONS
    if document['format'] == RECALL_FORMAT:
        decisions = decisions | {'recall-signoff'}
    frames = document['frames']
    demand(isinstance(frames, list) and 1 <= len(frames) <= MAX_FRAMES)
    verified = {}
    roles = None if previous is None else [task['role'] for task in previous['inputs']['tasks']]
    roster_size = None if previous is None else len(previous['inputs']['roles'])
    first = None
    for index, frame in enumerate(frames):
        recall = isinstance(frame, dict) and frame.get('decision') == 'recall-signoff'
        required = ('revision', 'decision', 'inputs', 'forecast_sha256')
        fields(frame, (*required, 'recalled_tasks') if recall else required)
        rev = integer(frame['revision'], 1, 2**63 - 1)
        if first is None:
            first = rev
            demand(previous is None or rev == previous['revision'] + 1)
        demand(rev == first + index)
        demand(isinstance(frame['decision'], str) and frame['decision'] in decisions)
        expected = frame['forecast_sha256']
        demand(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected))
        report = replay(frame['inputs'], transferred_roles=transferred_roles)
        grouping = [task['role'] for task in frame['inputs']['tasks']]
        size = len(frame['inputs']['roles'])
        if recall:
            prior_inputs = previous['inputs'] if previous is not None else None
            if prior_inputs is not None:
                demand(len(prior_inputs['tasks']) == len(grouping))
            verify_recall(prior_inputs, frame['inputs'], frame['recalled_tasks'])
        if roles is not None:
            demand(len(roles) == len(grouping) and roster_size == size)
            moves = sum(a != b for a, b in zip(roles, grouping))
            if transferred_roles and frame['decision'] == 'transfer-role':
                verify_transfer(previous['inputs'], frame['inputs'], previous['forecast'])
            elif not (transferred_roles and frame['decision'] == 'restore'):
                demand(moves == 0)
        roster_size = size
        roles = grouping
        demand(hmac.compare_digest(sha(canonical(report).encode('ascii')), expected))
        previous = verified[rev] = {**frame, 'forecast': report}
    return verified


def read_archive(path, expected):
    """Replay the complete ordered export, including transitions between files."""
    # The exporter stores up to 256 uncompressed 1 MiB parts plus ZIP headers.
    limit = 257 * 1024 * 1024
    demand(path.is_file() and path.stat().st_size <= limit)
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    demand(len(raw) <= limit and hmac.compare_digest(sha(raw), expected))
    verified = {}
    prior = None
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        parts = archive.infolist()
        demand(1 <= len(parts) <= 256)
        for part in parts:
            demand(part.compress_type == zipfile.ZIP_STORED and part.file_size <= 1024 * 1024)
            document = parse_json_bytes(archive.read(part))
            frames = verify_document(document, previous=prior)
            first, last = next(iter(frames)), next(reversed(frames))
            demand(part.filename == f'handoff-{first}-{last}.json')
            demand(len(verified) + len(frames) <= 256)
            verified.update(frames)
            prior = frames[last]
    return verified


def read_review(path, expected, *, archive=False):
    demand(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected))
    if archive:
        return read_archive(path, expected)
    raw = read_json_bytes(path)
    if not hmac.compare_digest(sha(raw), expected):
        raise RecordError('handoff bytes differ from the supplied SHA-256')
    return verify_document(parse_json_bytes(raw))


def compare_frames(before, after):
    def changes(old, new):
        return {key: {'before': old[key], 'after': new[key]} for key in old if old[key] != new[key]}
    tasks = []
    for i, (left, right) in enumerate(zip(before['inputs']['tasks'], after['inputs']['tasks']), 1):
        inputs = changes(left, right)
        outputs = changes(before['forecast']['tasks'][i-1], after['forecast']['tasks'][i-1])
        if inputs or outputs:
            tasks.append({'task': i, 'inputs': inputs, 'forecast': outputs})
    assumptions = changes({k: v for k, v in before['inputs'].items() if k != 'tasks'},
                          {k: v for k, v in after['inputs'].items() if k != 'tasks'})
    return {'before': before['revision'], 'after': after['revision'], 'tasks': tasks,
            'assumptions': assumptions, 'totals': changes({k: before['forecast'][k] for k in SUMMARY},
                                                        {k: after['forecast'][k] for k in SUMMARY})}


def task_row(frame, alias):
    """Follow this revision's prerequisites to find direct and inherited holds."""
    tasks = frame['inputs']['tasks']
    integer(alias, 1, len(tasks))
    pending, seen = [alias], set()
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            pending.extend(tasks[key - 1]['depends_on'])
    return {'revision': frame['revision'], 'decision': frame['decision'],
            'inputs': tasks[alias - 1], 'forecast': frame['forecast']['tasks'][alias - 1],
            'hold_sources': sorted(key for key in seen if tasks[key - 1]['open_exceptions'])}


def blocker_row(frame):
    """Expose overlapping causes even when the forecast shows just one status."""
    inputs = frame['inputs']
    tasks = dict(enumerate(inputs['tasks'], 1))
    sources, blocked = [], set()
    for number, task in tasks.items():
        if task['accepted']:
            continue
        causes = []
        if task['open_exceptions']:
            causes.append('held')
        observed = task['observed']
        if observed and observed['needs_recheck']:
            causes.append('needs_recheck')
        elif observed and observed['remaining'] == 0:
            causes.append('awaiting_acceptance')
        if 'awaiting_acceptance' not in causes and inputs['roles'][task['role'] - 1]['cap'] == 0:
            causes.append('unstaffed')
        if causes:
            affected = downstream(tasks, {number})
            blocked.update(affected)
            sources.append({'task': number, 'role': task['role'], 'causes': causes,
                            'affected_tasks': sorted(affected)})
    return {'revision': frame['revision'], 'decision': frame['decision'],
            'sources': sources, 'blocked_tasks': sorted(blocked)}


def preview_effect(frame, inputs):
    before = frame['forecast']
    # Original frames passed format-specific checks. Transfers can leave vacant roles.
    after = replay(inputs, transferred_roles=True) if inputs != frame['inputs'] else before
    proposed = {**frame, 'inputs': inputs, 'forecast': after}
    pairs = list(enumerate(zip(before['tasks'], after['tasks']), 1))
    return {
        'revision': frame['revision'],
        'before_finish': before['scheduled_finish'], 'after_finish': after['scheduled_finish'],
        'before_complete': before['complete_forecast'], 'after_complete': after['complete_forecast'],
        'newly_scheduled': [i for i, (old, new) in pairs
                            if old['status'] != 'scheduled' and new['status'] == 'scheduled'],
        'still_held': [i for i, (_, new) in pairs if new['status'] == 'held'],
        'newly_late': [i for i, (old, new) in pairs if not old['late_by_min'] and new['late_by_min']],
        'changes': compare_frames(frame, proposed)['tasks']}


def preview_changes(frames, workers, staff, aliases):
    """Replay each proposal once, including interactions between holds and staffing."""
    result = {}
    caps = {}
    if workers is not None:
        demand(len(workers) == 1)
        count = integer(workers[0], 1, 64)
        caps = {alias: integer(cap, 0, 64) for alias, cap in staff}
        active = {task['role'] for frame in frames.values() for task in frame['inputs']['tasks']}
        demand(len(caps) == len(staff) and caps.keys() <= active)
        result['preview_staffing'] = {'workers': count, 'staff': sorted(staff)}
    selected = sorted(set(aliases or []))
    if aliases is not None:
        sources = {i for frame in frames.values() for i, task in enumerate(frame['inputs']['tasks'], 1)
                   if task['open_exceptions']}
        demand(len(selected) == len(aliases) and set(selected) <= sources)
        result['preview_resolve'] = selected
    timeline = []
    for frame in frames.values():
        inputs = deepcopy(frame['inputs'])
        if workers is not None:
            inputs['workers'] = count
            assigned = {task['role'] for task in inputs['tasks']}
            for alias in assigned & caps.keys():
                inputs['roles'][alias - 1]['cap'] = caps[alias]
        removed = 0
        for alias in selected:
            task = inputs['tasks'][alias - 1]
            removed += task['open_exceptions']
            task['open_exceptions'] = 0
        effect = preview_effect(frame, inputs)
        if aliases is not None:
            effect['removed_exceptions'] = removed
        if workers is not None:
            effect['before_workers'] = frame['inputs']['workers']
            effect['vacant_roles'] = sorted(caps.keys() - assigned)
            effect['no_longer_scheduled'] = [
                item['task'] for item in effect['changes']
                if item['forecast'].get('status', {}).get('before') == 'scheduled']
        timeline.append(effect)
    return {**result, 'timeline': timeline}


def finish_by(frame, target):
    """Find the first total worker count that meets a finish target under this scheduler."""
    integer(target, 1, MAX_CALENDAR_WAVE)
    inputs, recorded = frame['inputs'], frame['forecast']
    row = {'revision': frame['revision'], 'decision': frame['decision'],
           'recorded_workers': inputs['workers'], 'through_wave': inputs['through_wave'],
           'minimum_workers': None}
    if not recorded['complete_forecast']:
        return {**row, 'status': 'blocked'}
    work = [task for task in recorded['tasks'] if task['status'] == 'scheduled']
    if not work:
        return {**row, 'status': 'no_work'}
    waves = target - inputs['through_wave']
    if waves <= 0:
        return {**row, 'status': 'elapsed'}
    # A worker contributes at most one unit per wave. Each task uses at most
    # one worker, so adding workers beyond the task count cannot change a run.
    needed = sum(task['remaining_effort'] for task in work)
    lower = (needed + waves - 1) // waves
    for count in range(lower, len(work) + 1):
        # A different order of ready tasks can change the effect of outages.
        # Check in ascending order without assuming finishes are monotone.
        report = recorded if count == inputs['workers'] else replay(
            {**inputs, 'workers': count}, transferred_roles=True)
        if report['complete_forecast'] and report['scheduled_finish'] <= target:
            late = [i for i, task in enumerate(report['tasks'], 1)
                    if task['status'] == 'scheduled' and task['late_by_min']]
            return {**row, 'status': 'met', 'minimum_workers': count,
                    'finish': report['scheduled_finish'], 'late_tasks': late}
    return {**row, 'status': 'missed'}


def role_row(frame, alias):
    """Count forecast work only, using this frame's role assignments."""
    inputs = frame['inputs']
    integer(alias, 1, len(inputs['roles']))
    calendar = inputs['roles'][alias - 1]
    load = Counter()
    tasks, unscheduled = [], []
    for number, (task, row) in enumerate(zip(inputs['tasks'], frame['forecast']['tasks']), 1):
        if task['role'] != alias:
            continue
        tasks.append({'task': number, 'status': row['status'], 'remaining_effort': row['remaining_effort']})
        if not row['segments'] and row['remaining_effort'] != 0:
            unscheduled.append(number)
        # At most 64 scheduled waves per task. Never expand the intervening outages.
        for first, last in row['segments']:
            load.update(range(first, last + 1))
    peak = max(load.values(), default=0)
    return {'revision': frame['revision'], 'decision': frame['decision'],
            'workers': inputs['workers'], 'through_wave': inputs['through_wave'], **calendar,
            'tasks': tasks, 'unscheduled_tasks': unscheduled, 'scheduled_worker_waves': sum(load.values()),
            'peak_workers': peak, 'peak_wave': min((wave for wave in load if load[wave] == peak), default=None)}


def deadline_rows(frame):
    """Join numeric task aliases to the verified forecast for this revision."""
    rows = []
    for alias, (task, result) in enumerate(zip(frame['inputs']['tasks'], frame['forecast']['tasks']), 1):
        if task['due'] is None:
            continue
        low, high = result['late_by_min'], result['late_by_max']
        if low is None:
            basis, assessment = 'unavailable', 'unknown'
        else:
            basis = 'forecast' if result['status'] == 'scheduled' else 'observation'
            assessment = 'late' if low > 0 else 'on_time' if high == 0 else 'uncertain'
        rows.append({'task': alias, 'due': task['due'], 'status': result['status'],
                     'basis': basis, 'assessment': assessment, 'late_by_min': low, 'late_by_max': high})
    return rows


def finish_evidence(frame, alias):
    """Use the verified schedule or observation, never the acceptance wave."""
    row = frame['forecast']['tasks'][alias - 1]
    if row['status'] == 'scheduled':
        return 'forecast', row['finish'], row['finish']
    observed = frame['inputs']['tasks'][alias - 1]['observed']
    if not observed or observed['needs_recheck'] or observed['remaining']:
        return 'unavailable', None, None
    exact = observed['completed_wave']
    if exact is not None:
        return 'observation', exact, exact
    return 'observation', observed['earliest_completion'], observed['completed_by_wave']


def assess_date(low, high, due):
    if due is None:
        return None
    if low is None:
        return 'unknown'
    return 'late' if low > due else 'on_time' if high <= due else 'uncertain'


def commitments_at(frames, anchor):
    """Follow the anchor's dates by numeric task alias, including cleared dates."""
    demand(anchor in frames)
    dates = {row['task']: row['due'] for row in deadline_rows(frames[anchor])}
    demand(dates)
    timeline = []
    for revision, frame in frames.items():
        if revision < anchor:
            continue
        commitments = []
        for alias, due in dates.items():
            basis, low, high = finish_evidence(frame, alias)
            commitments.append({
                'task': alias, 'original_due': due, 'current_due': frame['inputs']['tasks'][alias - 1]['due'],
                'basis': basis, 'assessment': assess_date(low, high, due),
                'variance_min': None if low is None else low - due,
                'variance_max': None if high is None else high - due,
            })
        timeline.append({'revision': revision, 'decision': frame['decision'], 'commitments': commitments})
    return {'anchor': anchor, 'timeline': timeline}


def deadline_edits(frames):
    """Isolate the effect of a date edit while holding the later evidence fixed."""
    edits = []
    previous = None
    for revision, frame in frames.items():
        current = frame['inputs']['tasks']
        if previous is not None:
            for alias, (old, new) in enumerate(zip(previous, current), 1):
                before, after = old['due'], new['due']
                if before == after:
                    continue
                kind = ('added' if before is None else 'removed' if after is None else
                        'extended' if after > before else 'tightened')
                basis, low, high = finish_evidence(frame, alias)
                edits.append({
                    'revision': revision, 'decision': frame['decision'], 'task': alias, 'kind': kind,
                    'previous_due': before, 'current_due': after, 'basis': basis,
                    'finish_min': low, 'finish_max': high, 'previous_rule': assess_date(low, high, before),
                    'current_rule': assess_date(low, high, after),
                })
        previous = current
    return edits


def deadline_changes(frames):
    """Show changes to dated tasks between adjacent reviews, without inferring earlier history."""
    changes = []
    prior = None
    for rev, frame in frames.items():
        current = {row['task']: row for row in deadline_rows(frame)}
        if prior is not None:
            for task in sorted(prior.keys() | current.keys()):
                before, after = prior.get(task), current.get(task)
                if before != after:
                    changes.append({'revision': rev, 'decision': frame['decision'], 'task': task,
                                    'before': before, 'after': after})
        prior = current
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_version_flag(parser)
    parser.add_argument('file', type=Path)
    parser.add_argument('--archive', action='store_true', help='read the whole ZIP from planner handoff --archive')
    parser.add_argument('--sha256', required=True, help='expected exact file digest from the operator')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--finish-by', type=int, metavar='WAVE',
                       help='find the fewest workers that forecast a complete schedule by WAVE per revision')
    group.add_argument('--blockers', action='store_true',
                       help='trace all scheduling blockers to their sources and dependent tasks')
    group.add_argument('--commitments-at', type=int, metavar='REVISION',
                       help='follow the deadlines at one included revision through later forecasts and observations')
    group.add_argument('--deadline-edits', action='store_true',
                       help='compare old and new dates using the same later finish evidence')
    group.add_argument('--deadline-changes', action='store_true',
                       help='list changed deadline rows between consecutive revisions')
    group.add_argument('--deadlines', action='store_true',
                       help='review dated tasks, forecast or completion evidence and delay bounds across the range')
    parser.add_argument('--preview-resolve', type=int, nargs='+', action='extend', metavar='N',
                        help='forecast clearing task exceptions, optionally together with --preview-staffing')
    group.add_argument('--preview-staffing', type=int, action='append', metavar='WORKERS',
                       help='forecast a shared worker count at each revision, optionally with --staff')
    parser.add_argument('--staff', type=int, nargs=2, action='append', default=[], metavar=('ROLE', 'CAP'),
                        help='set a numeric role limit for --preview-staffing, once per role')
    group.add_argument('--role', type=int, metavar='N',
                       help='trace scheduled load, peak staffing and unscheduled tasks for one numeric role')
    group.add_argument('--task', type=int, metavar='N',
                       help='trace a numeric task and the sources of its holds across every revision')
    group.add_argument('--revision', type=int)
    group.add_argument('--compare', type=int, nargs=2, metavar=('BEFORE', 'AFTER'))
    args = parser.parse_args()
    if args.preview_resolve is not None and (args.blockers or args.deadlines or args.deadline_changes or args.role is not None
                                             or args.commitments_at is not None or args.deadline_edits
                                             or args.task is not None or args.compare is not None
                                             or args.revision is not None or args.finish_by is not None):
        parser.error('--preview-resolve can only be combined with a staffing preview')
    try:
        frames = read_review(args.file, args.sha256, archive=args.archive)
        demand(not args.staff or args.preview_staffing is not None)
        if args.preview_staffing is not None or args.preview_resolve is not None:
            result = preview_changes(frames, args.preview_staffing, args.staff, args.preview_resolve)
        elif args.finish_by is not None:
            result = {'finish_by': args.finish_by,
                      'timeline': [finish_by(frame, args.finish_by) for frame in frames.values()]}
        elif args.compare is not None:
            left, right = args.compare
            demand(left in frames and right in frames)
            result = compare_frames(frames[left], frames[right])
        elif args.role is not None:
            result = {'role': args.role, 'timeline': [role_row(frame, args.role) for frame in frames.values()]}
        elif args.task is not None:
            result = {'task': args.task, 'timeline': [task_row(frame, args.task) for frame in frames.values()]}
        elif args.blockers:
            result = {'timeline': [blocker_row(frame) for frame in frames.values()]}
        elif args.commitments_at is not None:
            result = commitments_at(frames, args.commitments_at)
        elif args.deadline_edits:
            result = {'edits': deadline_edits(frames)}
        elif args.deadline_changes:
            result = {'changes': deadline_changes(frames)}
        elif args.deadlines:
            result = {'timeline': [{'revision': rev, 'decision': frame['decision'],
                                    'deadlines': deadline_rows(frame)} for rev, frame in frames.items()]}
        elif args.revision is not None:
            demand(args.revision in frames)
            result = frames[args.revision]
        else:
            result = {'timeline': [{'revision': rev, 'decision': frame['decision'],
                                    **{k: frame['forecast'][k] for k in SUMMARY}} for rev, frame in frames.items()]}
        print(json.dumps({'ok': True, 'sha256': args.sha256, **result}, sort_keys=True, ensure_ascii=True))
        return 0
    except (RecordError, ValueError, OSError, TypeError, KeyError, RecursionError, zipfile.BadZipFile, RuntimeError):
        print(json.dumps({'ok': False, 'reason': 'handoff, digest or requested revisions failed verification'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
