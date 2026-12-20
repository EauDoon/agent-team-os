"""Find a defensible postponement of one deadline with every peer commitment fixed."""

from itertools import combinations

if __package__:
    from .deadline_check import MAX_SEARCH_WAVES, checked_witness, deadline_check
    from .planning_model import MAX_CALENDAR_WAVE, assignments_by_id, forecast
    from .workflows import RecordError
else:
    from deadline_check import MAX_SEARCH_WAVES, checked_witness, deadline_check
    from planning_model import MAX_CALENDAR_WAVE, assignments_by_id, forecast
    from workflows import RecordError


MAX_DATE_CHECKS = 12


def _joint_dates(state, protect):
    context = deadline_check(state)
    due = context['due']
    if not due:
        raise RecordError('joint deadline study requires outstanding deadlines')
    if len(protect) != len(set(protect)) or set(protect) - due.keys():
        raise RecordError('protect distinct outstanding deadlines only')
    return context, sorted(due.keys() - set(protect))


def deadline_relief(state, protect):
    """Find smallest sets of due dates to renegotiate. Never remove the work itself."""
    context, movable = _joint_dates(state, protect)
    if len(movable) > 5:
        raise RecordError('protect more dates to leave at most five negotiable deadlines')
    result = {'protected': sorted(protect), 'minimum_dates': None, 'options': [], 'trials': []}
    for count in range(len(movable) + 1):
        unresolved = False
        for keys in combinations(movable, count):
            retained = {k: v for k, v in state['deadlines'].items() if k not in keys}
            trial = deadline_check({**state, 'deadlines': retained}) if keys else context
            check = trial['baseline']
            result['trials'].append({'relax': list(keys), 'status': check['status'],
                                     'reason': check.get('reason')})
            if check['status'] in ('feasible', 'no_outstanding_deadlines'):
                result['options'].append({'relax': list(keys), 'remaining_due': trial['due'],
                                          'witness': check.get('witness')})
            elif check['status'] != 'infeasible':
                unresolved = True
        if result['options']:
            return {**result, 'status': 'minimum', 'minimum_dates': count, 'options_complete': not unresolved}
        if unresolved:
            return {**result, 'status': 'unknown', 'options_complete': False}
    return {**result, 'status': 'infeasible', 'options_complete': True}


def deadline_shift(state, protect, max_waves):
    """Test a common offset in increasing order, retaining protected and settled dates."""
    context, movable = _joint_dates(state, protect)
    if not 1 <= max_waves <= MAX_DATE_CHECKS:
        raise RecordError(f'max-waves must be between 1 and {MAX_DATE_CHECKS}')
    if any(context['due'][key] + max_waves > MAX_CALENDAR_WAVE for key in movable):
        raise RecordError('requested shift exceeds the planning calendar')
    result = {'protected': sorted(protect), 'movable': movable, 'minimum_waves': None,
              'max_waves': max_waves, 'trials': []}
    for delta in range(max_waves + 1 if movable else 1):
        dates = dict(state['deadlines'])
        for key in movable:
            dates[key] += delta
        trial = deadline_check({**state, 'deadlines': dates}) if delta else context
        check = trial['baseline']
        result['trials'].append({'waves': delta, 'status': check['status'], 'reason': check.get('reason')})
        if check['status'] == 'feasible':
            return {**result, 'status': 'minimum', 'minimum_waves': delta, 'due': trial['due'],
                    'witness': check['witness']}
        if check['status'] != 'infeasible':
            return {**result, 'status': 'unknown'}
    return {**result, 'status': 'infeasible'}


class DateBounds:
    """A rejected date rules out its prefix; a checked witness admits its whole suffix."""

    def __init__(self, target, original, latest):
        self.target = target
        self.original = original
        self.latest = latest
        self.trials = {}
        self.rejection = None
        self.offer = None

    @property
    def lower(self):
        return self.original if self.rejection is None else self.rejection['through_wave'] + 1

    def keep_witness(self, witness, source):
        date = max(self.original, witness['due_finishes'][self.target])
        if date < self.lower:
            raise RecordError('conflicting deadline evidence')
        if date <= self.latest and (self.offer is None or date < self.offer['due_wave']):
            self.offer = {'due_wave': date, 'additional_waves': date - self.original,
                          'source': source, 'witness': witness}

    def record(self, date, result):
        status = result['status']
        entry = {'due_wave': date, 'status': status}
        if status == 'feasible':
            entry['method'] = result['method']
            entry['target_finish'] = result['witness']['due_finishes'][self.target]
            self.keep_witness(result['witness'], result['method'])
        elif status == 'infeasible':
            certificate = result['certificate']
            through = date
            if certificate['kind'] == 'dependency_length' and certificate['task'] == self.target:
                through = max(through, min(self.latest, certificate['earliest_ignoring_capacity'] - 1))
            if self.offer and self.offer['due_wave'] <= through:
                raise RecordError('conflicting deadline evidence')
            if self.rejection is None or through > self.rejection['through_wave']:
                self.rejection = {'through_wave': through, 'tested_due_wave': date, 'certificate': certificate}
            entry['certificate_kind'] = certificate['kind']
        else:
            entry['reason'] = result['reason']
            entry.update({k: result[k] for k in ('gates', 'tasks', 'waves', 'transitions') if k in result})
        self.trials[date] = entry

    def next_date(self, exact_horizon):
        first = self.lower
        last = self.offer['due_wave'] - 1 if self.offer else self.latest
        if first > last or len(self.trials) >= MAX_DATE_CHECKS:
            return None
        # Try the outer boundary when no feasible date is known. Testing the original
        # solver's exact horizon first inside a very wide range can avoid wasted probes.
        if self.offer is None and last not in self.trials:
            return last
        if first <= exact_horizon < last and exact_horizon not in self.trials:
            return exact_horizon
        # Unknown evaluations do not tighten either bound. Split the widest remaining
        # untested interval; never silently step over an inconclusive date.
        visited = sorted(d for d in self.trials if first <= d <= last)
        edges = [first - 1, *visited, last + 1]
        gaps = [(b - a - 1, a + 1, b - 1) for a, b in zip(edges, edges[1:]) if b - a > 1]
        if not gaps:
            return None
        _, a, b = max(gaps, key=lambda gap: (gap[0], -gap[1]))
        return (a + b) // 2

    def outcome(self):
        if self.offer and self.offer['due_wave'] == self.original:
            return 'original_date_feasible'
        if self.offer and self.offer['due_wave'] == self.lower:
            return 'minimum_extension'
        if self.lower > self.latest:
            return 'no_feasible_date_in_window'
        return 'feasible_upper_bound' if self.offer else 'unknown'


def retain_segments(segments, state, context, bounds, source):
    """Retain an existing complete schedule only after checking the target and every peer."""
    keys = context['required_assignments']
    if any(not segments.get(key) for key in keys):
        return
    selected = {key: segments[key] for key in keys}
    finish = {key: spans[-1][1] for key, spans in selected.items()}
    if any(finish[key] > deadline for key, deadline in context['due'].items() if key != bounds.target):
        return
    proposed = max(bounds.original, finish[bounds.target])
    if proposed > bounds.latest:
        return
    due = {**context['due'], bounds.target: proposed}
    observed = state.get('observations', {})
    effort = {key: observed[key]['remaining'] if key in observed else state['efforts'].get(key, 1)
              for key in keys}
    witness = checked_witness(selected, state, assignments_by_id(state), due, effort, context['through_wave'])
    bounds.keep_witness(witness, source)


def forecast_segments(state):
    return {key: row['segments'] for key, row in forecast(state)['assignments'].items()}


def deadline_extension(state, target, latest):
    if target not in state['deadlines']:
        raise RecordError('target must name an assignment with a recorded deadline')
    original = state['deadlines'][target]
    if type(latest) is not int or not original <= latest <= MAX_CALENDAR_WAVE:
        raise RecordError('latest wave must be at or after the original deadline and inside the planning calendar')
    context = deadline_check(state)
    if target not in context['due']:
        raise RecordError('target deadline belongs to an already completed or accepted output')
    peers = {key: due for key, due in context['due'].items() if key != target}
    initial = context['baseline']
    bounds = DateBounds(target, original, latest)
    bounds.record(original, initial)
    proof = {'target': target, 'original_due_wave': original, 'latest_allowed_wave': latest,
             'protected_deadlines': peers, 'through_wave': context['through_wave'],
             'required_assignments': context['required_assignments'],
             'original_reference': initial['reference_deadlines'],
             'limits': {'candidate_dates': MAX_DATE_CHECKS, 'per_schedule': context['search_limits']}}

    peer_check = None
    if peers and initial['status'] != 'feasible':
        peer_state = {**state, 'deadlines': {k: v for k, v in state['deadlines'].items() if k != target}}
        peer_check = deadline_check(peer_state)['baseline']
    if peer_check and peer_check['status'] == 'infeasible':
        proof.update(status='protected_deadlines_infeasible', peer_certificate=peer_check['certificate'])
    elif initial.get('reason') == 'operator_decisions_required':
        proof.update(status='unknown', limiting_reason='operator_decisions_required', gates=initial['gates'])
    else:
        if initial['status'] != 'feasible' and bounds.lower <= latest:
            retain_segments(forecast_segments(state), state, context, bounds, 'original_forecast_rechecked')
            if peer_check and peer_check['status'] == 'feasible':
                # A target that feeds a peer can appear in the peer witness even after
                # removing its own deadline. Reuse evidence the operator already has.
                retain_segments(peer_check['witness']['segments'], state, context, bounds,
                                'protected_peer_witness_rechecked')
                if bounds.offer is None or bounds.offer['due_wave'] > bounds.lower:
                    retain_segments(forecast_segments(peer_state), state, context, bounds,
                                    'protected_peer_forecast_rechecked')
        while (candidate := bounds.next_date(context['through_wave'] + MAX_SEARCH_WAVES)) is not None:
            variant = {**state, 'deadlines': {**state['deadlines'], target: candidate}}
            bounds.record(candidate, deadline_check(variant)['baseline'])
        proof['status'] = bounds.outcome()
        if proof['status'] in ('unknown', 'feasible_upper_bound'):
            proof['limiting_reason'] = ('candidate_date_limit' if len(bounds.trials) >= MAX_DATE_CHECKS
                                        else 'inconclusive_schedule_checks')

    no_date = proof['status'] in ('no_feasible_date_in_window', 'protected_deadlines_infeasible')
    proof.update(earliest_not_ruled_out=None if no_date else bounds.lower, checked_offer=bounds.offer,
                 ruled_out=bounds.rejection, date_checks=list(bounds.trials.values()))
    return proof
