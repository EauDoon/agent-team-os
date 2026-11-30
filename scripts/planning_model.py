"""Resource-constrained forecasts for operator-authored planning scenarios."""

from collections import Counter

if __package__:
    from .inspect_records import downstream, inspect_plan, require_record
    from .workflows import RecordError
else:
    from inspect_records import downstream, inspect_plan, require_record
    from workflows import RecordError


def initial_state(plan, source_digest):
    require_record('plan', plan)
    return {
        'plan': plan, 'source_sha256': source_digest, 'workers': plan.get('budget', {}).get('max_parallel', 1),
        'efforts': {}, 'role_caps': {}, 'outages': {}, 'deadlines': {},
        'accepted': [], 'exceptions': {},
    }


def bounded(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise RecordError(f'{label} must be between {minimum} and {maximum}')
    return value


def short_text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise RecordError(f'{label} must contain 1 to 500 characters')
    return value


def assignments_by_id(state):
    return {item['id']: item for item in state['plan']['assignments']}


def open_holds(state):
    return {row['assignment'] for row in state['exceptions'].values() if row['status'] == 'open'}


def change(state, args):
    assignments = assignments_by_id(state)
    roles = {item['brief']['role'] for item in assignments.values()}
    assignment = getattr(args, 'assignment', None)
    if assignment is not None and assignment not in assignments:
        raise RecordError('unknown assignment')
    if hasattr(args, 'role') and args.role not in roles:
        raise RecordError('unknown role')
    if args.command == 'effort':
        state['efforts'][assignment] = bounded(args.waves, 1, 64, 'effort')
    elif args.command == 'workers':
        ceiling = int(state['plan'].get('budget', {}).get('max_parallel', 64))
        state['workers'] = bounded(args.count, 1, ceiling, 'worker count')
    elif args.command == 'staff':
        state['role_caps'][args.role] = bounded(args.count, 0, 64, 'role capacity')
    elif args.command in ('outage', 'remove-outage'):
        first = bounded(args.first, 1, 4096, 'first wave')
        last = bounded(args.last, first, 4096, 'last wave')
        windows = state['outages'].setdefault(args.role, [])
        if args.command == 'remove-outage':
            if [first, last] not in windows:
                raise RecordError('outage window is not recorded')
            windows.remove([first, last])
            if not windows:
                del state['outages'][args.role]
            return
        if any(start <= last and first <= end for start, end in windows):
            raise RecordError('outage overlaps an existing window')
        if sum(map(len, state['outages'].values())) >= 64:
            raise RecordError('at most 64 outage windows are supported')
        windows.append([first, last])
        windows.sort()
    elif args.command == 'deadline':
        state['deadlines'][assignment] = bounded(args.wave, 1, 8192, 'deadline')
    elif args.command == 'clear-deadline':
        if assignment not in state['deadlines']:
            raise RecordError('assignment has no deadline')
        del state['deadlines'][assignment]
    elif args.command == 'accept':
        if assignment in downstream(assignments, open_holds(state)):
            raise RecordError('resolve blocking exceptions before accepting work')
        accepted = set(state['accepted']) | {assignment}
        inspect_plan(state['plan'], sorted(accepted))
        state['accepted'] = sorted(accepted)
    elif args.command == 'retract':
        if assignment not in state['accepted']:
            raise RecordError('assignment has no accepted output')
        affected = downstream(assignments, {assignment})
        state['accepted'] = sorted(set(state['accepted']) - affected)
    elif args.command == 'depend':
        previous = assignments[assignment]['depends_on']
        if set(previous) == set(args.on) and len(args.on) == len(previous):
            raise RecordError('dependencies are unchanged')
        assignments[assignment]['depends_on'] = sorted(args.on)
        require_record('plan', state['plan'])
        state['accepted'] = sorted(set(state['accepted']) - downstream(assignments, {assignment}))
    elif args.command == 'open':
        short_text(args.key, 'exception key')
        short_text(args.owner, 'exception owner')
        if args.key in state['exceptions']:
            raise RecordError('exception key is already recorded')
        if len(state['exceptions']) >= 256:
            raise RecordError('at most 256 exceptions per scenario are supported')
        if assignment in state['accepted']:
            raise RecordError('retract accepted work before placing an exception')
        state['exceptions'][args.key] = {
            'assignment': assignment, 'owner': args.owner, 'reason': args.reason, 'status': 'open'}
    elif args.command == 'resolve':
        entry = state['exceptions'].get(args.key)
        if not entry or entry['status'] != 'open':
            raise RecordError('exception is unknown or already resolved')
        entry.update(status='resolved', resolution=args.reason, resolved_by=args.actor)
    else:
        raise RecordError('unknown planning operation')


def forecast(state):
    """Schedule one unit per worker per wave, pausing assignments during role outages."""
    items = assignments_by_id(state)
    accepted = set(state['accepted'])
    roles = {key: row['brief']['role'] for key, row in items.items()}
    holds = open_holds(state)
    zero_staff = {key for key in items if state['role_caps'].get(roles[key]) == 0} - accepted
    held = downstream(items, holds)
    unstaffed = downstream(items, zero_staff) - accepted
    unavailable = held | unstaffed
    pending = set(items) - accepted - unavailable
    durations = {key: state['efforts'].get(key, 1) for key in items}
    remaining = durations.copy()
    finished = set(accepted)
    dependencies = {key: set(row['depends_on']) for key, row in items.items()}
    stages = inspect_plan(state['plan'])['stages']
    tails = {}
    for stage in reversed(stages):
        for key in stage:
            if key in pending:
                tails[key] = durations[key] + max((v for child, v in tails.items()
                                                    if key in dependencies[child]), default=0)
    segments = {key: [] for key in items}
    wave = 0
    while pending:
        wave += 1
        # All outages end by 4096 and all remaining effort fits in 4096 waves.
        if wave > 8192:
            raise RecordError('forecast horizon exceeded')
        available = {role: 0 if any(a <= wave <= b for a, b in state['outages'].get(role, []))
                     else state['role_caps'].get(role, state['workers']) for role in set(roles.values())}
        used = Counter()
        ready = (key for key in pending if dependencies[key] <= finished)
        order = sorted(ready, key=lambda key: (not segments[key], state['deadlines'].get(key, 8193),
                                               -tails[key], key))
        selected = []
        for key in order:
            role = roles[key]
            if used[role] >= available[role]:
                continue
            used[role] += 1
            selected.append(key)
            if len(selected) == state['workers']:
                break
        for key in selected:
            spans = segments[key]
            if spans and spans[-1][1] == wave - 1:
                spans[-1][1] = wave
            else:
                spans.append([wave, wave])
            remaining[key] -= 1
            if not remaining[key]:
                pending.remove(key)
                finished.add(key)

    rows = {}
    for key in sorted(items):
        spans = segments[key]
        end = spans[-1][1] if spans else None
        state_name = ('accepted' if key in accepted else 'held' if key in held else
                      'unstaffed' if key in unstaffed else 'scheduled')
        due = state['deadlines'].get(key)
        rows[key] = dict(status=state_name, role=roles[key], effort=durations[key], segments=spans,
                         depends_on=sorted(dependencies[key]),
                         finish=end, deadline=due, late_by=max(0, end - due) if end and due else None)
    return {
        'model': 'preemptible-role-waves/v2', 'workers': state['workers'], 'assignments': rows,
        'scheduled_finish': wave, 'complete_forecast': not unavailable,
        'late': sorted(key for key, row in rows.items() if row['late_by']),
        'unforecastable_deadlines': sorted(unavailable & state['deadlines'].keys()),
        'role_caps': state['role_caps'], 'outages': state['outages'], 'exceptions': state['exceptions'],
        'exception_impact': {key: sorted(downstream(items, {row['assignment']}))
                             for key, row in state['exceptions'].items() if row['status'] == 'open'},
        'accepted': sorted(accepted),
    }


def compare(left, right):
    result = {}
    for key in sorted(left['assignments'].keys() | right['assignments'].keys()):
        before, after = left['assignments'].get(key), right['assignments'].get(key)
        if before != after:
            result[key] = {'before': before, 'after': after}
    settings = {key: {'before': left[key], 'after': right[key]}
                for key in ('workers', 'role_caps', 'outages', 'exceptions')
                if left[key] != right[key]}
    return {'assignments_changed': result, 'assumptions_changed': settings,
            'scheduled_finish_delta': right['scheduled_finish'] - left['scheduled_finish'],
            'complete_before': left['complete_forecast'], 'complete_after': right['complete_forecast'],
            'newly_late': sorted(set(right['late']) - set(left['late'])),
            'no_longer_late': sorted(key for key in left['late']
                                     if right['assignments'].get(key, {}).get('late_by') == 0),
            'newly_unforecastable_deadlines': sorted(set(right['unforecastable_deadlines']) -
                                                     set(left['unforecastable_deadlines']))}
