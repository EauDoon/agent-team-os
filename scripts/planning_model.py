"""Resource-constrained forecasts for operator-authored planning scenarios."""

from collections import Counter
from copy import deepcopy

if __package__:
    from .inspect_records import downstream, inspect_plan, require_record
    from .workflows import RecordError
else:
    from inspect_records import downstream, inspect_plan, require_record
    from workflows import RecordError


# Largest integer shared exactly by Python and IEEE-754 JSON consumers.
MAX_CALENDAR_WAVE = (1 << 53) - 1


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


def planning_roles(state):
    if 'role_catalog' in state:
        return state['role_catalog']
    return sorted({item['brief']['role'] for item in state['plan']['assignments']})


def review_transfer(state, assignment, target_role):
    items = assignments_by_id(state)
    if assignment not in items:
        raise RecordError('unknown assignment')
    roster = planning_roles(state)
    if target_role not in roster:
        raise RecordError('incoming role must belong to the imported roster')
    current = items[assignment]['brief']['role']
    observation = state.get('observations', {}).get(assignment)
    cutoff = state.get('through_wave', 0)
    review = {'assignment': assignment, 'outgoing_role': current, 'incoming_role': target_role,
              'through_wave': cutoff}
    if current == target_role:
        return {**review, 'status': 'same_role'}, None
    if assignment in state['accepted'] or (observation and not observation['remaining']
                                           and not observation['needs_recheck']):
        return {**review, 'status': 'settled'}, None
    if (assignment in downstream(items, open_holds(state)) or
            not set(items[assignment]['depends_on']) <= set(state['accepted']) or
            (observation and observation['needs_recheck'])):
        return {**review, 'status': 'operator_gate'}, None
    if not observation or observation['through_wave'] != cutoff or not observation['spent']:
        return {**review, 'status': 'current_progress_required'}, None
    if state['role_caps'].get(target_role, state['workers']) == 0:
        return {**review, 'status': 'incoming_role_unstaffed'}, None
    candidate = deepcopy(state)
    candidate['role_catalog'] = roster
    assignments_by_id(candidate)[assignment]['brief']['role'] = target_role
    require_record('plan', candidate['plan'])
    difference = compare(forecast(state), forecast(candidate))
    return {**review, 'status': 'ready', 'cumulative_spent': observation['spent'],
            'remaining': observation['remaining'], 'forecast_change': difference}, candidate


def open_holds(state):
    return {row['assignment'] for row in state['exceptions'].values() if row['status'] == 'open'}


def flag_rechecks(state, affected):
    for key in state.get('observations', {}).keys() & affected:
        state['observations'][key]['needs_recheck'] = True


def change(state, args):
    assignments = assignments_by_id(state)
    roles = planning_roles(state)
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
        first = bounded(args.first, 1, MAX_CALENDAR_WAVE, 'first wave')
        last = bounded(args.last, first, min(first + 4095, MAX_CALENDAR_WAVE), 'last wave')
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
        state['deadlines'][assignment] = bounded(args.wave, 1, MAX_CALENDAR_WAVE, 'deadline')
    elif args.command == 'clear-deadline':
        if assignment not in state['deadlines']:
            raise RecordError('assignment has no deadline')
        del state['deadlines'][assignment]
    elif args.command == 'accept':
        if assignment in state['accepted']:
            raise RecordError('assignment is already accepted')
        observed = state.get('observations', {}).get(assignment)
        if observed and observed.get('needs_recheck'):
            raise RecordError('recheck the observed work after the dependency change')
        if observed and observed['remaining'] > 0:
            raise RecordError('record completed work before accepting an observed assignment')
        if assignment in downstream(assignments, open_holds(state)):
            raise RecordError('resolve blocking exceptions before accepting work')
        accepted = set(state['accepted']) | {assignment}
        inspect_plan(state['plan'], sorted(accepted))
        state['accepted'] = sorted(accepted)
        if state.get('through_wave'):
            state.setdefault('accepted_wave', {}).setdefault(assignment, state['through_wave'])
    elif args.command == 'retract':
        if assignment not in state['accepted']:
            raise RecordError('assignment has no accepted output')
        affected = downstream(assignments, {assignment})
        flag_rechecks(state, affected)
        state['accepted'] = sorted(set(state['accepted']) - affected)
    elif args.command == 'depend':
        previous = assignments[assignment]['depends_on']
        if set(previous) == set(args.on) and len(args.on) == len(previous):
            raise RecordError('dependencies are unchanged')
        assignments[assignment]['depends_on'] = sorted(args.on)
        require_record('plan', state['plan'])
        affected = downstream(assignments, {assignment})
        flag_rechecks(state, affected)
        state['accepted'] = sorted(set(state['accepted']) - affected)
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


def observation_start(state, parents, previous_wave):
    """Additional effort must follow both the prior report and known approvals."""
    accepted = state.get('accepted_wave', {})
    return max([previous_wave] + [accepted.get(parent, 0) for parent in parents])


def review_rechecks(state):
    """Find invalidated observations eligible for a fresh report at this cutoff."""
    cutoff = state.get('through_wave', 0)
    tasks = assignments_by_id(state)
    accepted = set(state['accepted'])
    impacts = {key: downstream(tasks, {row['assignment']})
               for key, row in state['exceptions'].items() if row['status'] == 'open'}
    ready, blocked, items = [], [], {}
    for key, row in sorted(state.get('observations', {}).items()):
        if not row['needs_recheck']:
            continue
        parents = tasks[key]['depends_on']
        missing = sorted(set(parents) - accepted)
        holds = sorted(name for name, affected in impacts.items() if key in affected)
        maximum = None
        if missing or holds:
            blocked.append(key)
        else:
            ready.append(key)
            start = observation_start(state, parents, row['through_wave'])
            maximum = row['spent'] + max(0, cutoff - start)
        items[key] = {'previous_wave': row['through_wave'], 'spent': row['spent'],
                      'maximum_spent': maximum, 'unaccepted_prerequisites': missing,
                      'blocking_exceptions': holds}
    return {'through_wave': cutoff, 'ready': ready, 'blocked': blocked, 'items': items}


def observe(state, record, amend=False):
    """Apply a bounded cumulative report from the operator inside one revision."""
    if not isinstance(record, dict) or set(record) != {'through_wave', 'assignments'}:
        raise RecordError('observation must contain through_wave and assignments')
    through = bounded(record['through_wave'], 1, MAX_CALENDAR_WAVE, 'observation wave')
    rows = record['assignments']
    if not isinstance(rows, list) or len(rows) > 64:
        raise RecordError('an observation supports up to 64 assignment rows')
    cutoff = state.get('through_wave', 0)
    if not rows and (amend or through <= cutoff):
        raise RecordError('an empty report must advance the calendar')
    if not amend and through < cutoff:
        raise RecordError('observation predates the current scenario calendar')
    items = assignments_by_id(state)
    accepted = set(state['accepted'])
    held = downstream(items, open_holds(state))
    observations = state.setdefault('observations', {})
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or not {'id', 'spent', 'remaining'} <= row.keys()
                or row.keys() - {'id', 'spent', 'remaining', 'completed_wave'}):
            raise RecordError('each observation requires id, spent and remaining')
        key = row['id']
        if not isinstance(key, str) or key not in items or key in seen:
            raise RecordError('observed assignments must be unique and known')
        seen.add(key)
        if key in accepted:
            raise RecordError('retract acceptance before revising observed work')
        parents = items[key]['depends_on']
        if key in held or not set(parents) <= accepted:
            raise RecordError('observed work needs accepted prerequisites and cleared holds')
        spent = bounded(row['spent'], 0, through, 'cumulative spent effort')
        remaining = bounded(row['remaining'], 0, 64, 'remaining effort')
        if not spent and not remaining:
            raise RecordError('completion needs observed effort')
        old = observations.get(key, {})
        recheck = old.get('needs_recheck', False)
        if amend:
            if recheck:
                raise RecordError('record a new observation to recheck changed dependencies')
            if old.get('through_wave') != through:
                raise RecordError('amend only the latest observation for each selected assignment')
            previous_spent, previous_wave = old['previous_spent'], old['previous_wave']
            previous_remaining = old['previous_remaining']
        else:
            if through == old.get('through_wave') and not recheck:
                raise RecordError('use amend to correct an existing observation at this wave')
            previous_spent, previous_wave = old.get('spent', 0), old.get('through_wave', 0)
            previous_remaining = old.get('remaining')
        start = observation_start(state, parents, previous_wave)
        elapsed = max(0, through - start)
        if not previous_spent <= spent <= previous_spent + elapsed:
            raise RecordError('spent effort conflicts with earlier work or available elapsed waves')
        # A correction can withdraw a mistaken reopening or additional effort.
        # Keep only the immediately preceding checkpoint's completion evidence.
        prior_finish = old.get('previous_completion') if amend else None
        if not amend and not recheck and previous_remaining == 0:
            prior_finish = {field: old[field] for field in
                            ('earliest_completion', 'completed_by_wave', 'completed_wave')}
        completed = None
        completed_by = None
        earliest = None
        if remaining == 0:
            same_completion = not recheck and old.get('remaining') == 0 and old.get('spent') == spent
            if same_completion:
                earliest = old['earliest_completion']
                completed_by = old['completed_by_wave']
                # A later cumulative report can repeat an earlier completion.
                # Omitting its date during a correction must preserve that evidence.
                completed = None if amend and completed_by == through else old['completed_wave']
            elif amend and prior_finish and spent == previous_spent:
                earliest = prior_finish['earliest_completion']
                completed_by = prior_finish['completed_by_wave']
                completed = prior_finish['completed_wave']
            else:
                earliest = max(1, start + spent - previous_spent)
                if previous_remaining and not recheck:
                    earliest = max(earliest, previous_wave + 1)
                completed_by = through
            if 'completed_wave' in row:
                completed = bounded(row['completed_wave'], earliest, completed_by, 'completion wave')
                if same_completion and not amend and old['completed_wave'] not in (None, completed):
                    raise RecordError('use amend to correct the reported completion wave')
        elif 'completed_wave' in row:
            raise RecordError('unfinished work cannot have an exact completion wave')
        observations[key] = {'through_wave': through, 'spent': spent, 'remaining': remaining,
                             'baseline_effort': old.get('baseline_effort', state['efforts'].get(key, 1)),
                             'previous_spent': previous_spent, 'previous_wave': previous_wave,
                             'previous_remaining': previous_remaining, 'needs_recheck': False,
                             'completed_wave': completed, 'completed_by_wave': completed_by,
                             'earliest_completion': earliest}
        if prior_finish:
            observations[key]['previous_completion'] = prior_finish
    state['through_wave'] = max(cutoff, through)
    return {'through_wave': through, 'assignments': sorted(rows, key=lambda row: row['id'])}


def forecast(state):
    """Schedule one unit per worker per wave, pausing assignments during role outages."""
    items = assignments_by_id(state)
    accepted = set(state['accepted'])
    roles = {key: row['brief']['role'] for key, row in items.items()}
    holds = open_holds(state)
    observations = state.get('observations', {})
    cutoff = state.get('through_wave', 0)
    rechecks = {key for key, row in observations.items() if row.get('needs_recheck')}
    recheck_dependents = downstream(items, rechecks) - rechecks - accepted
    waiting = {key for key, row in observations.items() if row['remaining'] == 0} - accepted - rechecks
    waiting_dependents = downstream(items, waiting) - waiting - accepted
    zero_staff = {key for key in items if state['role_caps'].get(roles[key]) == 0} - accepted - waiting
    held = downstream(items, holds)
    unstaffed = downstream(items, zero_staff) - accepted
    unavailable = held | unstaffed | waiting | waiting_dependents | rechecks | recheck_dependents
    pending = set(items) - accepted - unavailable
    durations = {key: state['efforts'].get(key, 1) for key in items}
    outstanding = {key: observations.get(key, {}).get('remaining', durations[key]) for key in items}
    remaining = outstanding.copy()
    finished = set(accepted)
    dependencies = {key: set(row['depends_on']) for key, row in items.items()}
    stages = inspect_plan(state['plan'])['stages']
    tails = {}
    for stage in reversed(stages):
        for key in stage:
            if key in pending:
                tails[key] = outstanding[key] + max((v for child, v in tails.items()
                                                    if key in dependencies[child]), default=0)
    segments = {key: [] for key in items}
    wave = cutoff
    while pending:
        wave += 1
        available = {role: 0 if any(a <= wave <= b for a, b in state['outages'].get(role, []))
                     else state['role_caps'].get(role, state['workers']) for role in set(roles.values())}
        used = Counter()
        ready = (key for key in pending if dependencies[key] <= finished)
        order = sorted(ready, key=lambda key: (not (segments[key] or observations.get(key, {}).get('spent')),
                                               state['deadlines'].get(key, MAX_CALENDAR_WAVE + 1),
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
        if not selected:
            # A validated DAG has a ready assignment. All ready roles are in
            # outages here; jump to the next ready role's opening.
            wave = min(last for key in order for first, last in state['outages'][roles[key]]
                       if first <= wave <= last)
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
        observation = observations.get(key)
        completed = observation['completed_wave'] if observation and key not in rechecks else None
        end = spans[-1][1] if spans else completed
        state_name = ('accepted' if key in accepted else 'held' if key in held else
                      'needs_recheck' if key in rechecks else
                      'waiting_for_recheck' if key in recheck_dependents else
                      'awaiting_acceptance' if key in waiting else
                      'waiting_for_acceptance' if key in waiting_dependents else
                      'unstaffed' if key in unstaffed else 'scheduled')
        due = state['deadlines'].get(key)
        low = high = end
        if end is None and observation and key not in rechecks:
            low, high = observation['earliest_completion'], observation['completed_by_wave']
        minimum = max(0, low - due) if low is not None and due is not None else None
        maximum = max(0, high - due) if high is not None and due is not None else None
        late_by = minimum if minimum == maximum else None
        rows[key] = dict(status=state_name, role=roles[key], effort=durations[key], segments=spans,
                         depends_on=sorted(dependencies[key]), observed=observation,
                         remaining_effort=None if key in rechecks else 0 if key in accepted else outstanding[key],
                         expected_variance=(observation['spent'] + observation['remaining'] -
                                            observation['baseline_effort']) if observation and key not in rechecks else None,
                         accepted_wave=state.get('accepted_wave', {}).get(key),
                         finish=end, deadline=due, late_by=late_by, late_by_min=minimum, late_by_max=maximum)
    return {
        'model': 'preemptible-role-waves/v2', 'workers': state['workers'], 'assignments': rows,
        'scheduled_finish': wave, 'complete_forecast': not unavailable, 'through_wave': cutoff,
        'observed_worker_waves': sum(row['spent'] for row in observations.values()),
        'remaining_worker_waves': None if rechecks else sum(row['remaining_effort'] for row in rows.values()),
        'unestimated_assignments': sorted(rechecks),
        'late': sorted(key for key, row in rows.items() if row['late_by_min']),
        'unforecastable_deadlines': sorted(key for key in unavailable & state['deadlines'].keys()
                                         if key not in waiting and rows[key]['finish'] is None),
        'unverified_completion_deadlines': sorted(key for key in (waiting | accepted) & state['deadlines'].keys()
                                                if rows[key]['late_by'] is None and not rows[key]['late_by_min']),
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
                for key in ('workers', 'role_caps', 'outages', 'exceptions', 'through_wave')
                if left[key] != right[key]}
    return {'assignments_changed': result, 'assumptions_changed': settings,
            'scheduled_finish_delta': right['scheduled_finish'] - left['scheduled_finish'],
            'observed_effort_delta': right['observed_worker_waves'] - left['observed_worker_waves'],
            'remaining_effort_delta': (right['remaining_worker_waves'] - left['remaining_worker_waves']
                                       if None not in (right['remaining_worker_waves'], left['remaining_worker_waves'])
                                       else None),
            'complete_before': left['complete_forecast'], 'complete_after': right['complete_forecast'],
            'newly_late': sorted(set(right['late']) - set(left['late'])),
            'no_longer_late': sorted(key for key in left['late']
                                     if right['assignments'].get(key, {}).get('late_by') == 0),
            'newly_unforecastable_deadlines': sorted(set(right['unforecastable_deadlines']) -
                                                     set(left['unforecastable_deadlines']))}
