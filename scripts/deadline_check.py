"""Check joint due-date feasibility for recorded, preemptible one-worker assignments."""

from collections import Counter
from graphlib import TopologicalSorter
from itertools import combinations

if __package__:
    from .planning_model import (MAX_CALENDAR_WAVE, assignments_by_id, bounded, forecast,
                                     open_holds, planning_roles)
    from .workflows import RecordError
else:
    from planning_model import (MAX_CALENDAR_WAVE, assignments_by_id, bounded, forecast,
                                     open_holds, planning_roles)
    from workflows import RecordError


MAX_SEARCH_TASKS = 10
MAX_SEARCH_WAVES = 32
MAX_TRANSITIONS = 60000


def ancestors(seeds, items, accepted):
    required = set()
    pending = list(seeds)
    while pending:
        key = pending.pop()
        if key not in required and key not in accepted:
            required.add(key)
            pending.extend(items[key]['depends_on'])
    return required


def target_timing(state, target, finish_by):
    """Back-plan one target, separating dependency bounds from the actual forecast."""
    bounded(finish_by, 1, MAX_CALENDAR_WAVE, 'finish wave')
    report = forecast(state)
    rows = report['assignments']
    accepted = set(report['accepted'])
    if target not in rows or target in accepted:
        raise RecordError('select a known, unaccepted target')
    required = ancestors([target], rows, accepted)
    blockers = {k: rows[k]['status'] for k in required if rows[k]['status'] != 'scheduled'}
    result = dict(target=target, finish_by=finish_by, through_wave=report['through_wave'],
                  blockers=blockers, scheduled_finish=None, scheduled_margin=None, forecast_delay=None,
                  earliest_finish=None, dependency_margin=None, windows={}, critical=[])
    # Unconfirmed completions and stale estimates cannot supply valid durations.
    if any(not rows[k]['remaining_effort'] for k in required):
        return result

    parents = {k: set(rows[k]['depends_on']) & required for k in required}
    order = tuple(TopologicalSorter(parents).static_order())
    windows = result['windows']
    for key in order:
        start = 1 + max((windows[p]['earliest_finish'] for p in parents[key]),
                        default=report['through_wave'])
        effort = rows[key]['remaining_effort']
        windows[key] = dict(remaining=effort, earliest_start=start, earliest_finish=start + effort - 1)
    latest = {target: finish_by}
    for key in reversed(order):
        row = windows[key]
        start = latest[key] - row['remaining'] + 1
        row.update(latest_start=start, latest_finish=latest[key], slack=start - row['earliest_start'])
        for parent in parents[key]:
            latest[parent] = min(latest.get(parent, finish_by), start - 1)

    earliest = windows[target]['earliest_finish']
    margin = finish_by - earliest
    result.update(earliest_finish=earliest, dependency_margin=margin,
                  critical=sorted(k for k in windows if windows[k]['slack'] == margin))
    if not blockers:
        scheduled = rows[target]['finish']
        result.update(scheduled_finish=scheduled, forecast_delay=scheduled - earliest,
                      scheduled_margin=finish_by - scheduled)
    return result


def availability(state, role, wave):
    if any(first <= wave <= last for first, last in state['outages'].get(role, [])):
        return 0
    return min(state['workers'], state['role_caps'].get(role, state['workers']))


def capacity_certificate(state, items, due, effort, accepted, cutoff):
    """Necessary conditions. Each due prefix includes all unfinished ancestors."""
    earliest = {}
    def finish(key):
        if key not in earliest:
            parents = [p for p in items[key]['depends_on'] if p not in accepted]
            earliest[key] = effort[key] + max((finish(p) for p in parents), default=cutoff)
        return earliest[key]

    for key, deadline in sorted(due.items(), key=lambda pair: (pair[1], pair[0])):
        if finish(key) > deadline:
            return {'kind': 'dependency_length', 'task': key, 'due': deadline,
                    'earliest_ignoring_capacity': finish(key)}

    for deadline in sorted(set(due.values())):
        required = ancestors((key for key, d in due.items() if d <= deadline), items, accepted)
        waves = max(0, deadline - cutoff)
        load = sum(effort[key] for key in required)
        slots = waves * state['workers']
        if load > slots:
            return {'kind': 'total_capacity', 'due': deadline, 'tasks': sorted(required),
                    'required_worker_waves': load, 'available_worker_waves': slots}
        roles = {items[key]['brief']['role'] for key in required}
        for role in sorted(roles):
            tasks = sorted(key for key in required if items[key]['brief']['role'] == role)
            load = sum(effort[key] for key in tasks)
            lost = sum(max(0, min(last, deadline) - max(first, cutoff + 1) + 1)
                       for first, last in state['outages'].get(role, []))
            slots = (waves - lost) * min(state['workers'], state['role_caps'].get(role, state['workers']))
            if load > slots:
                return {'kind': 'role_capacity', 'role': role, 'due': deadline, 'tasks': tasks,
                        'required_worker_waves': load, 'available_worker_waves': slots}
    return None


def checked_witness(segments, state, items, due, effort, cutoff):
    """Check actual worker-waves, precedence, staffing, blackouts and all due dates."""
    if set(segments) != set(effort):
        raise RecordError('deadline witness coverage is inconsistent')
    usage = Counter()
    role_usage = Counter()
    finish = {}
    for key, spans in segments.items():
        count = 0
        previous = cutoff
        role = items[key]['brief']['role']
        for first, last in spans:
            if first <= previous or last < first or last - first + 1 > effort[key] - count:
                raise RecordError('deadline witness has an invalid interval')
            count += last - first + 1
            for wave in range(first, last + 1):
                usage[wave] += 1
                role_usage[role, wave] += 1
                if usage[wave] > state['workers'] or role_usage[role, wave] > availability(state, role, wave):
                    raise RecordError('deadline witness exceeds capacity')
            previous = last
        if count != effort[key] or (key in due and previous > due[key]):
            raise RecordError('deadline witness violates effort or date')
        finish[key] = previous
    for key in segments:
        start = segments[key][0][0]
        if any(finish[parent] >= start for parent in items[key]['depends_on'] if parent in finish):
            raise RecordError('deadline witness violates precedence')
    return {'segments': segments, 'due_finishes': {key: finish[key] for key in sorted(due)}}


def reconstruct(layers, final, keys, cutoff):
    slots = []
    current = final
    for layer in reversed(layers):
        previous, selected = layer[current]
        slots.append(selected)
        current = previous
    segments = {key: [] for key in keys}
    for wave, selected in enumerate(reversed(slots), cutoff + 1):
        for index in selected:
            spans = segments[keys[index]]
            if spans and spans[-1][1] == wave - 1:
                spans[-1][1] = wave
            else:
                spans.append([wave, wave])
    return segments


def search(state, items, due, effort, cutoff):
    """Enumerate legal subsets including idling; equal remaining vectors at one wave share futures."""
    keys = sorted(effort)
    horizon = max(due.values()) - cutoff
    if len(keys) > MAX_SEARCH_TASKS or horizon > MAX_SEARCH_WAVES:
        return {'status': 'unknown', 'reason': 'search_scope_limit', 'tasks': len(keys), 'waves': horizon}
    positions = {key: index for index, key in enumerate(keys)}
    parents = [[positions[p] for p in items[key]['depends_on'] if p in positions] for key in keys]
    roles = [items[key]['brief']['role'] for key in keys]
    due_indices = [(positions[key], deadline) for key, deadline in due.items()]
    initial = tuple(effort[key] for key in keys)
    frontier = {initial}
    layers = []
    transitions = 0
    for wave in range(cutoff + 1, max(due.values()) + 1):
        next_layer = {}
        caps = {role: availability(state, role, wave) for role in set(roles)}
        for remaining in sorted(frontier):
            ready = [i for i, work in enumerate(remaining) if work and caps[roles[i]]
                     and all(remaining[p] == 0 for p in parents[i])]
            for size in range(min(len(ready), state['workers']), -1, -1):
                for selected in combinations(ready, size):
                    if transitions >= MAX_TRANSITIONS:
                        return {'status': 'unknown', 'reason': 'transition_limit', 'transitions': transitions}
                    transitions += 1
                    load = Counter(roles[i] for i in selected)
                    if any(value > caps[role] for role, value in load.items()):
                        continue
                    after = list(remaining)
                    for i in selected:
                        after[i] -= 1
                    # An assignment can consume at most one worker per future wave.
                    if any(after[i] > max(0, deadline - wave) for i, deadline in due_indices):
                        continue
                    after = tuple(after)
                    if after in next_layer:
                        continue
                    next_layer[after] = (remaining, selected)
                    if not any(after):
                        segments = reconstruct([*layers, next_layer], after, keys, cutoff)
                        return {'status': 'feasible', 'method': 'enumerated_witness', 'transitions': transitions,
                                'witness': checked_witness(segments, state, items, due, effort, cutoff)}
        if not next_layer:
            return {'status': 'infeasible', 'certificate': {'kind': 'exhausted_frontier',
                    'wave': wave, 'transitions': transitions}}
        layers.append(next_layer)
        frontier = next_layer.keys()
    # Every relevant task is due or precedes a due task; no unfinished path can survive its final due wave.
    raise RecordError('deadline search ended with an inconsistent frontier')


def assess(state, items, due, required, cutoff, report, known_witness=None):
    accepted = set(state['accepted'])
    observed = state.get('observations', {})
    reference = {key: {'due': d, 'forecast_finish': report['assignments'][key]['finish']}
                 for key, d in sorted(due.items())}
    result = {'reference_deadlines': reference}
    if not due:
        return {**result, 'status': 'no_outstanding_deadlines'}
    gates = {}
    holds = open_holds(state)
    for key in sorted(required):
        row = observed.get(key)
        if key in holds:
            gates[key] = 'open_exception'
        elif row and row['needs_recheck']:
            gates[key] = 'needs_recheck'
        elif row and not row['remaining']:
            gates[key] = 'awaiting_acceptance'
    if gates:
        return {**result, 'status': 'unknown', 'reason': 'operator_decisions_required', 'gates': gates}

    effort = {key: observed[key]['remaining'] if key in observed else state['efforts'].get(key, 1)
              for key in sorted(required)}
    if all(entry['forecast_finish'] is not None and entry['forecast_finish'] <= entry['due']
           for entry in reference.values()):
        segments = {key: report['assignments'][key]['segments'] for key in sorted(required)}
        return {**result, 'status': 'feasible', 'method': 'existing_forecast',
                'witness': checked_witness(segments, state, items, due, effort, cutoff)}
    if known_witness is not None:
        return {**result, 'status': 'feasible', 'method': 'rechecked_baseline_witness',
                'witness': checked_witness(known_witness['segments'], state, items, due, effort, cutoff)}
    certificate = capacity_certificate(state, items, due, effort, accepted, cutoff)
    if certificate:
        return {**result, 'status': 'infeasible', 'certificate': certificate}
    return {**result, **search(state, items, due, effort, cutoff)}


def settled_target(state, key):
    observation = state.get('observations', {}).get(key)
    return key in state['accepted'] or bool(observation and observation['remaining'] == 0
                                            and not observation['needs_recheck'])


def deadline_staffing(state):
    """Find the smallest allowed workforce with a verified joint schedule."""
    ceiling = int(state['plan'].get('budget', {}).get('max_parallel', 64))
    # No task can use two workers at once. Counts above the task count
    # cannot make additional schedules possible, even during role outages.
    limit = min(ceiling, len(state['plan']['assignments']))
    trials = []
    result = {'recorded_workers': int(state['workers']), 'worker_limit': limit,
              'minimum_workers': None, 'trials': trials}
    for workers in range(1, limit + 1):
        check = deadline_check({**state, 'workers': workers})
        outcome = check['baseline']
        trials.append({'workers': workers, **outcome})
        if workers == 1:
            result.update({key: value for key, value in check.items() if key not in ('baseline', 'workers')})
        if outcome['status'] == 'feasible':
            return {**result, 'status': 'minimum_found', 'minimum_workers': workers}
        if outcome['status'] != 'infeasible':
            # A higher count could work, but would not be a proven minimum.
            return {**result, 'status': outcome['status']}
    return {**result, 'status': 'infeasible'}


def deadline_check(state, role_slot=None):
    # Original wire plans allow integral JSON numbers such as 2.0 for staffing.
    state = {**state, 'workers': int(state['workers'])}
    items = assignments_by_id(state)
    cutoff = state.get('through_wave', 0)
    report = forecast(state)
    settled = {}
    due = {}
    for key, deadline in sorted(state['deadlines'].items()):
        row = report['assignments'][key]
        if settled_target(state, key):
            settled[key] = {field: row[field] for field in ('deadline', 'finish', 'late_by_min', 'late_by_max')}
        else:
            due[key] = deadline
    required = ancestors(due, items, set(state['accepted']))
    baseline = assess(state, items, due, required, cutoff, report)
    result = {'through_wave': cutoff, 'due': due, 'required_assignments': sorted(required),
              'historical_deadlines': settled, 'workers': state['workers'], 'baseline': baseline,
              'search_limits': {'tasks': MAX_SEARCH_TASKS, 'waves': MAX_SEARCH_WAVES,
                                'transitions': MAX_TRANSITIONS}}
    if role_slot is None:
        return result
    if role_slot not in planning_roles(state):
        raise RecordError('unknown role for deadline counterfactual')
    before = min(state['workers'], state['role_caps'].get(role_slot, state['workers']))
    after = min(state['workers'], before + 1)
    alternative = baseline
    if before != after:
        variant = {**state, 'role_caps': {**state['role_caps'], role_slot: after}}
        alternative = assess(variant, items, due, required, cutoff, forecast(variant),
                             known_witness=baseline.get('witness'))
    pair = (baseline['status'], alternative['status'])
    if before == after:
        effect = 'no_effective_capacity_change'
    elif pair == ('infeasible', 'feasible'):
        effect = 'one_role_slot_restores_feasibility'
    elif baseline['status'] == 'feasible':
        effect = 'feasible_without_extra_slot'
    elif alternative['status'] == 'infeasible':
        effect = 'one_role_slot_insufficient'
    else:
        effect = 'undetermined'
    result['intervention'] = {'role': role_slot, 'effective_slots_before': before, 'effective_slots_after': after,
                              'workers': state['workers'], 'effect': effect, 'result': alternative}
    return result
