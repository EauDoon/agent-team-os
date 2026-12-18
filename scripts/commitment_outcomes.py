"""Adjudicate a frozen cohort of due dates using recorded work on one scenario."""

if __package__:
    from .deadline_check import ancestors, settled_target
    from .planning_model import assignments_by_id
else:
    from deadline_check import ancestors, settled_target
    from planning_model import assignments_by_id


def outcome(due, observation):
    """A lower delay bound can prove a miss even when completion remains undated."""
    result = {'verdict': 'indeterminate', 'late_by_min': None, 'late_by_max': None}
    if observation is None:
        return {**result, 'basis': 'no_work_report'}
    if observation['needs_recheck']:
        return {**result, 'basis': 'work_requires_recheck'}
    if observation['remaining'] > 0:
        wave = observation['through_wave']
        return {**result, 'basis': 'reported_unfinished', 'unfinished_through': wave,
                'verdict': 'missed' if wave >= due else 'indeterminate',
                'late_by_min': max(0, wave + 1 - due)}
    exact = observation['completed_wave']
    low = observation['earliest_completion'] if exact is None else exact
    high = observation['completed_by_wave'] if exact is None else exact
    return {'basis': 'completion_interval' if exact is None else 'exact_completion',
            'verdict': 'met' if high <= due else 'missed' if low > due else 'indeterminate',
            'earliest_completion': low, 'latest_completion': high,
            'late_by_min': max(0, low - due), 'late_by_max': max(0, high - due)}


def commitment_outcomes(name, anchor, committed, revision, evidence, changes, reset):
    items = assignments_by_id(committed)
    rows = {}
    totals = dict(met=0, missed=0, indeterminate=0)
    for key, due in sorted(committed['deadlines'].items()):
        if settled_target(committed, key):
            continue
        ancestry = ancestors((key,), items, set())
        changed = min((changes[k] for k in ancestry if k in changes),
                      key=lambda event: event['revision'], default=None)
        if reset or changed:
            decision = {'basis': 'commitment_restored_away' if reset else 'scope_or_output_reopened',
                        'event': reset or changed, 'verdict': 'indeterminate',
                        'late_by_min': None, 'late_by_max': None}
        else:
            decision = outcome(due, evidence.get('observations', {}).get(key))
        rows[key] = {'committed_due': due, 'current_due': evidence['deadlines'].get(key),
                     'accepted': key in evidence['accepted'],
                     'accepted_wave': evidence.get('accepted_wave', {}).get(key), **decision}
        totals[decision['verdict']] += 1
    return {'scenario': name, 'commitment_revision': anchor, 'revision': revision,
            'through_wave': evidence.get('through_wave', 0), 'assignments': rows, 'counts': totals}


def compare_outcomes(before, after):
    """Explain changed results for one fixed cohort, even when counts are equal."""
    prior = before['assignments']
    current = after['assignments']
    changed = [key for key in sorted(prior) if prior[key] != current[key]]

    def newly(verdict):
        return [key for key in changed
                if prior[key]['verdict'] != verdict and current[key]['verdict'] == verdict]

    def different(*fields):
        return [key for key in changed
                if any(prior[key][field] != current[key][field] for field in fields)]

    return {'from_revision': before['revision'], 'from_counts': before['counts'],
            'newly_met': newly('met'), 'newly_missed': newly('missed'),
            'now_indeterminate': newly('indeterminate'),
            'delay_bounds_changed': different('late_by_min', 'late_by_max'),
            'current_due_changed': different('current_due'),
            'previous': {key: prior[key] for key in changed}}
