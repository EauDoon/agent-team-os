#!/usr/bin/env python3
"""Inspect local operator records without scheduling or changing their state."""

import argparse
import json
from datetime import datetime
from pathlib import Path

try:
    from .check import (CONNECT_CONTRACTS, ROOT, check_document, load_json, masked_diagnostics, parse_json_bytes,
                        read_json_bytes, shape_failures)
    from .contracts import violations
    from .version import add_version_flag
    from .contracts import json_equal
    from .workflows import (MAX_CONNECTION_FAILURES, MAX_CONNECTION_MESSAGES, RecordError, connection_report,
                            distinct_messages, negotiate, negotiation_sets, resource_key)
except ImportError:
    from check import (CONNECT_CONTRACTS, ROOT, check_document, load_json, masked_diagnostics, parse_json_bytes,
                       read_json_bytes, shape_failures)
    from contracts import violations
    from version import add_version_flag
    from contracts import json_equal
    from workflows import (MAX_CONNECTION_FAILURES, MAX_CONNECTION_MESSAGES, RecordError, connection_report,
                           distinct_messages, negotiate, negotiation_sets, resource_key)

GENERIC_ERROR = 'records or inspection arguments are invalid or unreadable'
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_MESSAGE_FILES = 256


def require_record(kind: str, document: object) -> None:
    if check_document(kind, document):
        raise RecordError('record does not conform', shape_failures(kind, document))


def downstream(assignments: dict, seeds: set[str]) -> set[str]:
    affected = set(seeds)
    while True:
        expanded = affected | {key for key, item in assignments.items() if set(item['depends_on']) & affected}
        if expanded == affected:
            return affected
        affected = expanded


def inspect_plan(plan: object, accepted: list[str] | None = None, *, blocked: list[str] | None = None,
                 invalidate: list[str] | None = None) -> dict:
    require_record('plan', plan)
    by_id = {item['id']: item for item in plan['assignments']}
    accepted = [] if accepted is None else accepted
    if any(not isinstance(item, str) for item in accepted) or len(set(accepted)) != len(accepted):
        raise RecordError('accepted assignment IDs must be unique strings')
    accepted_ids = set(accepted)
    if not accepted_ids <= by_id.keys():
        raise RecordError('unknown accepted assignment')
    if any(not set(by_id[item]['depends_on']) <= accepted_ids for item in accepted_ids):
        raise RecordError('accepted assignments must include their accepted dependencies')
    invalidate = [] if invalidate is None else invalidate
    if (any(not isinstance(item, str) for item in invalidate) or len(set(invalidate)) != len(invalidate)
            or not set(invalidate) <= accepted_ids):
        raise RecordError('invalidated IDs must be unique accepted assignments')
    invalidated = downstream(by_id, set(invalidate)) & accepted_ids
    accepted_ids -= invalidated
    blocked = [] if blocked is None else blocked
    if (any(not isinstance(item, str) for item in blocked) or len(set(blocked)) != len(blocked)
            or not set(blocked) <= by_id.keys() or set(blocked) & accepted_ids):
        raise RecordError('blocked IDs must be unique known unaccepted assignments')
    blocked_ids = set(blocked)
    held = downstream(by_id, blocked_ids)
    remaining = {key: set(item['depends_on']) for key, item in by_id.items()}
    stages = []
    while remaining:
        ready = sorted(key for key, dependencies in remaining.items() if not dependencies)
        if not ready:
            raise RecordError('routing dependency cycle')
        stages.append(ready)
        remaining = {key: dependencies - set(ready) for key, dependencies in remaining.items() if key not in ready}
    waiting = [{'id': key, 'unaccepted_dependencies': sorted(set(item['depends_on']) - accepted_ids)}
               for key, item in sorted(by_id.items()) if key not in accepted_ids]
    ready = [item['id'] for item in waiting if not item['unaccepted_dependencies'] and item['id'] not in held]
    limit = plan.get('budget', {}).get('max_parallel')
    if isinstance(limit, float) and limit.is_integer():
        limit = int(limit)
    return {'route': plan['route'], 'stages': stages, 'accepted': sorted(accepted_ids),
            'invalidated': sorted(invalidated),
            'ready': ready,
            'ready_batches': [ready[start:start + limit] for start in range(0, len(ready), limit)] if limit else None,
            'waiting': [item for item in waiting if item['unaccepted_dependencies']],
            'blocked': sorted(blocked_ids), 'blocked_dependents': sorted(held - blocked_ids),
            'max_parallel': limit,
            'note': 'Readiness means dependency acceptance only; it does not authorize or start work.'}


def inspect_capacity(plan: object, *, accepted=None, blocked=None, workers=None, focus=None,
                     invalidate=None, release_impact=False):
    """Unit-duration DAG what-if. Report a feasible schedule, never claim optimal makespan."""
    readiness = inspect_plan(plan, accepted, blocked=blocked, invalidate=invalidate)
    if workers is not None and (type(workers) is not int or not 1 <= workers <= 64):
        raise RecordError('workers must be between 1 and 64')
    assignments = {r['id']: r for r in plan['assignments']}
    if focus is not None and focus not in assignments:
        raise RecordError('unknown focus assignment')
    topo = [n for layer in readiness['stages'] for n in layer]
    deps = {n: set(r['depends_on']) for n,r in assignments.items()}
    users = {n: set() for n in topo}
    ancestors, descendants = {}, {}
    for n in topo:
        ancestors[n] = set(deps[n])
        for p in deps[n]:
            users[p].add(n)
            ancestors[n].update(ancestors[p])
    for n in reversed(topo):
        descendants[n] = set(users[n])
        for child in users[n]:
            descendants[n].update(descendants[child])
    held = set(readiness['blocked'] + readiness['blocked_dependents'])
    active = set(topo) - held - set(readiness['accepted'])
    starts, tails, prefix = {}, {}, {}
    for n in topo:
        if n not in active:
            continue
        best = max((starts[p] + 1 for p in deps[n] & active), default=0)
        starts[n] = best
        parents = sorted(p for p in deps[n] & active if starts[p] + 1 == best)
        prefix[n] = (prefix[parents[0]] if parents else []) + [n]
    depth = max(starts.values(), default=-1) + 1
    for n in reversed(topo):
        if n in active:
            tails[n] = 1 + max((tails[c] for c in users[n] & active), default=0)
    slack = {n: depth - starts[n] - tails[n] for n in sorted(active)}
    path = min((v for v in prefix.values() if len(v) == depth), default=[])
    budget_cap = readiness['max_parallel']
    cap = workers or budget_cap or max(1, len(active))
    def schedule(capacity):
        waves, left = [], set(active)
        while left:
            choices = sorted((n for n in left if not deps[n] & left), key=lambda n: (-tails[n],n))
            batch = choices[:capacity]
            waves.append(batch)
            left.difference_update(batch)
        return waves
    waves = schedule(cap)
    redundant = {n: sorted(p for p in deps[n] if any(p in ancestors[other] for other in deps[n] - {p}))
                 for n in sorted(topo)}
    role_load = {}
    for n in sorted(active):
        role_load.setdefault(assignments[n]['brief']['role'], []).append(n)
    budget = plan.get('budget')
    focus_row = None if focus is None else {
        'id': focus, 'prerequisites': sorted(ancestors[focus]), 'dependent_outputs': [
            {'assignment': n, 'output': assignments[n]['output']} for n in sorted(descendants[focus])]}
    extra = {}
    if invalidate:
        extra['invalidated'] = readiness['invalidated']
    if release_impact:
        # A single release frees exactly those tasks with just that one hold in their ancestry.
        blockers = set(readiness['blocked'])
        accepted_ids = set(readiness['accepted'])
        releases = {n: {'returns_to_scope': [], 'immediately_ready': []} for n in readiness['blocked']}
        for n in sorted(held):
            causes = blockers & (ancestors[n] | {n})
            if len(causes) == 1:
                row = releases[next(iter(causes))]
                row['returns_to_scope'].append(n)
                if deps[n] <= accepted_ids:
                    row['immediately_ready'].append(n)
        extra['release_impact'] = releases
        if focus is not None:
            # Every held ancestor must be released for this output. Replay
            # once with all other holds intact and the effective acceptances.
            release = blockers.intersection(ancestors[focus] | {focus})
            keep = sorted(blockers - release)
            replay = inspect_capacity(plan, accepted=sorted(accepted_ids), blocked=keep, workers=workers)
            schedule_after = replay['schedule']
            extra['focus_release'] = {
                'release': sorted(release), 'keep': keep,
                'returns_to_scope': sorted(held.difference(replay['held'])),
                'schedule': schedule_after,
                'focus_wave': next((wave for wave, batch in enumerate(schedule_after, 1)
                                    if focus in batch), 0),
            }
    return {**extra, 'model': 'unit-wave/v1', 'scope': 'unaccepted, unheld work; no jobs started',
            'held': sorted(held), 'remaining_in_scope': len(active),
            'completes_all_unaccepted': not held, 'requested_workers': workers,
            'cap_used': cap, 'declared_cap': budget_cap,
            'above_declared_cap': budget_cap is not None and cap > budget_cap,
            'critical_path': path, 'dependency_lower_bound': depth, 'slack_waves': slack,
            'critical_assignments': [n for n in slack if not slack[n]],
            'capacity_lower_bound': max(depth, (len(active)+cap-1)//cap), 'schedule': waves,
            'idle_worker_slots': cap*len(waves)-len(active), 'role_load': role_load,
            'capacity_scenarios': {str(c):len(schedule(c)) for c in sorted({1, cap, budget_cap or cap, min(64,2*cap)})},
            'redundant_direct_edges': {n:v for n,v in redundant.items() if v},
            'blocker_impact': {n: sorted(descendants[n] - set(readiness['accepted'])) for n in readiness['blocked']},
            'focus': focus_row,
            'budget_assumption': None if not budget else {
                'planned_assignments': len(topo), 'work_units_after_review_reserve': budget['total_work_units']-budget['review_reserve'],
                'headroom_if_one_unit_each': budget['total_work_units']-budget['review_reserve']-len(topo)},
            'note': 'One wave per assignment; schedules are illustrative, not time estimates, proofs of optimality, or authorization.'}


def recheck_causes(old, new, affected, seeds, global_changes):
    """Trace edits through both snapshots, including dependencies since removed."""
    def upstream(assignments, key):
        seen = set()
        pending = [key] if key in assignments else []
        while pending:
            item = pending.pop()
            if item not in seen:
                seen.add(item)
                pending.extend(assignments[item]['depends_on'])
        return seen & seeds

    return {'plan_fields': sorted(global_changes),
            'assignments': {key: sorted(upstream(old, key) | upstream(new, key)) for key in sorted(affected)}}


def capacity_impact(before, after, accepted, carried):
    """Compare the two remaining schedules using each plan's own parallel budget."""
    def forecast(plan, done):
        model = inspect_capacity(plan, accepted=sorted(done))
        positions = {key: wave for wave, batch in enumerate(model['schedule'], 1) for key in batch}
        return {'waves': len(model['schedule']), 'cap_used': model['cap_used'], 'finish_wave': positions}

    previous = forecast(before, accepted)
    current = forecast(after, carried)
    earlier, later = previous['finish_wave'], current['finish_wave']
    return {'before': previous, 'after': current, 'change_waves': current['waves'] - previous['waves'],
            'entered_schedule': sorted(later.keys() - earlier.keys()),
            'left_schedule': sorted(earlier.keys() - later.keys()),
            'finish_changes': {key: later[key] - earlier[key] for key in sorted(earlier.keys() & later.keys())
                               if later[key] != earlier[key]},
            'note': 'Unit-wave forecast only. The estimate does not authorize or start work.'}


def compare_plans(before: object, after: object, *, explain_rechecks=False) -> dict:
    require_record('plan', before)
    require_record('plan', after)
    old = {item['id']: item for item in before['assignments']}
    new = {item['id']: item for item in after['assignments']}
    normalize = lambda values: {resource_key(value) for value in values}
    changes = []
    scope_changed = set()
    for key in sorted(old.keys() & new.keys()):
        left, right = old[key], new[key]
        entry = {'id': key,
                 'write_resources_added': sorted(normalize(right['write_resources']) - normalize(left['write_resources'])),
                 'write_resources_removed': sorted(normalize(left['write_resources']) - normalize(right['write_resources'])),
                 'dependencies_added': sorted(set(right['depends_on']) - set(left['depends_on'])),
                 'dependencies_removed': sorted(set(left['depends_on']) - set(right['depends_on'])),
                 'brief_changes': {field: {'before': left['brief'].get(field), 'after': right['brief'].get(field)}
                                   for field in sorted(left['brief'].keys() | right['brief'].keys())
                                   if left['brief'].get(field) != right['brief'].get(field)}}
        if left['output'] != right['output']:
            entry['output_change'] = {'before': left['output'], 'after': right['output']}
        if any(value for field, value in entry.items() if field != 'id'):
            changes.append(entry)
            # Dispatch compares the six scope fields, not the optional marker
            # whose only legal value is the existing v0.1. Keep the raw diff.
            if (any(v for k, v in entry.items() if k not in {'id', 'brief_changes'})
                    or set(entry['brief_changes']) - {'role_brief_version'}):
                scope_changed.add(key)
    global_changes = {field: {'before': before.get(field), 'after': after.get(field)}
                      for field in sorted(before.keys() | after.keys()) if field != 'assignments'
                      and before.get(field) != after.get(field)}
    added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    seeds = set(added + removed) | scope_changed
    affected = downstream(old, seeds) | downstream(new, seeds)
    if global_changes:
        affected |= new.keys()
    extra = {}
    if explain_rechecks:
        extra['recheck_causes'] = recheck_causes(old, new, affected & new.keys(), seeds, global_changes)
    return {**extra, 'changed': bool(added or removed or changes or global_changes), 'assignments_added': added,
            'assignments_removed': removed, 'assignment_changes': changes, 'plan_changes': global_changes,
            'recheck_assignments': sorted(affected & new.keys()),
            'note': 'Compare scope and ownership before continuing; a delta grants no new authorization.'}


def inspection_date(value: str):
    if not isinstance(value, str):
        raise RecordError('date must use DD-MM-YYYY')
    try:
        parsed = datetime.strptime(value, '%d-%m-%Y').date()
    except ValueError:
        # strptime quotes its input in the message; replace it with fixed text.
        raise RecordError('date must use DD-MM-YYYY') from None
    if f'{parsed.day:02d}-{parsed.month:02d}-{parsed.year:04d}' != value:
        raise RecordError('date must use DD-MM-YYYY')
    return parsed


def locator_count(claim, sources):
    return len({sources[key]['locator'].strip() for key in claim['source_ids']} - {''})


def inspect_evidence(ledger: object, changed_sources: list[str] | None = None, *,
                     as_of: str | None = None, max_age_days: int | None = None,
                     required_claims: list[str] | None = None, min_locators: int | None = None,
                     expiring_within: int | None = None, require_through: str | None = None) -> dict:
    require_record('evidence', ledger)
    changed_sources = [] if changed_sources is None else changed_sources
    sources = {source['id']: source for source in ledger['sources']}
    if any(not isinstance(item, str) for item in changed_sources) or len(set(changed_sources)) != len(changed_sources):
        raise RecordError('changed source IDs must be unique strings')
    if not set(changed_sources) <= sources.keys():
        raise RecordError('unknown changed source')
    if min_locators is not None and (type(min_locators) is not int or min_locators < 1 or not required_claims):
        raise RecordError('a positive locator minimum requires selected claims')
    if expiring_within is not None and (type(expiring_within) is not int or expiring_within < 1 or as_of is None):
        raise RecordError('forecasting requires a positive horizon and a dated inspection')
    horizon = None
    if require_through is not None:
        if as_of is None or not required_claims:
            raise RecordError('handoff requires selected claims and a dated inspection')
        horizon = (inspection_date(require_through) - inspection_date(as_of)).days
        if horizon < 0:
            raise RecordError('handoff cannot precede inspection')
    forecast = []
    overdue = []
    freshness = None
    review_sources = set(changed_sources)
    if as_of is not None or max_age_days is not None:
        if as_of is None or type(max_age_days) is not int or max_age_days < 0:
            raise RecordError('freshness requires a date and nonnegative maximum age')
        reference_date = inspection_date(as_of)
        freshness = {'as_of': as_of, 'max_age_days': max_age_days, 'stale_sources': [],
                     'future_sources': [], 'unknown_date_sources': []}
        for key, source in sorted(sources.items()):
            try:
                age = (reference_date - inspection_date(source['inspected_on'])).days
            except ValueError:
                freshness['unknown_date_sources'].append(key)
                review_sources.add(key)
                continue
            if age < 0 or age > max_age_days:
                freshness['future_sources' if age < 0 else 'stale_sources'].append(key)
                if age > max_age_days:
                    overdue.append((max_age_days + 1 - age, key))
                review_sources.add(key)
            elif expiring_within is not None or horizon is not None:
                # A source is still current at the age limit.
                remaining = max_age_days + 1 - age
                if remaining <= max(expiring_within or 0, horizon or 0):
                    forecast.append((remaining, key))
    required_claims = [] if required_claims is None else required_claims
    selected = {claim['id']: claim for claim in ledger['claims']}
    if (any(not isinstance(key, str) or key not in selected for key in required_claims)
            or len(set(required_claims)) != len(required_claims)):
        raise RecordError('required claims must be distinct existing claim IDs')
    decisions = []
    for key in required_claims:
        claim = selected[key]
        flagged = sorted(set(claim['source_ids']) & review_sources)
        ready = claim['status'] == 'supported' and bool(claim['source_ids']) and not flagged
        decisions.append({'id': key, 'status': claim['status'], 'ready': ready, 'review_sources': flagged,
                          'next_step': claim['next_step']})
        if min_locators is not None:
            count = locator_count(claim, sources)
            decisions[-1].update(min_locators=min_locators, distinct_locators=count,
                                 ready=ready and count >= min_locators)
    references = {key: [] for key in sources}
    affected = []
    unresolved = []
    assumptions = []
    for claim in sorted(ledger['claims'], key=lambda item: item['id']):
        for source in claim['source_ids']:
            references[source].append(claim['id'])
        if set(claim['source_ids']) & review_sources:
            affected.append({'id': claim['id'], 'status': claim['status'],
                             'changed_sources': sorted(set(claim['source_ids']) & set(changed_sources)),
                             'review_sources': sorted(set(claim['source_ids']) & review_sources),
                             'statement': claim['statement'], 'next_step': claim['next_step']})
        if claim['status'] in {'unsupported', 'conflicting'}:
            unresolved.append({'id': claim['id'], 'status': claim['status'], 'next_step': claim['next_step']})
        if claim['status'] == 'assumption':
            assumptions.append(claim['id'])
    if expiring_within is not None:
        freshness['expiring_sources'] = [
            {'id': source, 'days_until_stale': days, 'claim_ids': references[source]}
            for days, source in sorted(forecast) if days <= expiring_within]
    handoff = {}
    if horizon is not None:
        required = set(required_claims)
        handoff['require_through'] = require_through
        handoff['refresh_plan'] = [
            {'id': source, 'days_until_stale': days, 'claim_ids': sorted(required.intersection(references[source]))}
            for days, source in sorted(overdue + forecast)
            if days <= horizon and not required.isdisjoint(references[source])]
    return {**handoff, **({'required_claims': decisions} if decisions else {}),
            'source_claims': dict(sorted(references.items())), 'affected_claims': affected,
            'freshness': freshness,
            'unresolved_claims': unresolved, 'assumptions': assumptions,
            'unused_sources': sorted(key for key, claims in references.items() if not claims),
            'note': 'Affected claims need reinspection; their recorded status has not been changed.'}


def support_changes(before: dict, after: dict) -> dict:
    """Track recorded support by claim ID, independently of source rechecks."""
    old = {claim['id']: claim for claim in before['claims']}
    new = {claim['id']: claim for claim in after['claims']}
    result = {'removed': [], 'downgraded': [], 'gained': []}
    for key in sorted(old.keys() | new.keys()):
        previous = old.get(key, {}).get('status')
        current = new.get(key, {}).get('status')
        if (previous == 'supported') == (current == 'supported'):
            continue
        if current == 'supported':
            kind = 'gained'
        else:
            kind = 'removed' if key not in new else 'downgraded'
        result[kind].append({'id': key, 'before': previous, 'after': current,
                             'next_step': new.get(key, {}).get('next_step')})
    return result


def compare_evidence(before: object, after: object, *, include_support: bool = False,
                     preserve_locators: int | None = None) -> dict:
    require_record('evidence', before)
    require_record('evidence', after)
    result = {}
    for group in ('sources', 'claims'):
        old = {item['id']: item for item in before[group]}
        new = {item['id']: item for item in after[group]}
        def comparable(item):
            return {**item, 'source_ids': sorted(item['source_ids'])} if group == 'claims' else item
        result[group + '_added'] = sorted(new.keys() - old.keys())
        result[group + '_removed'] = sorted(old.keys() - new.keys())
        result[group + '_changed'] = sorted(key for key in old.keys() & new.keys()
                                           if comparable(old[key]) != comparable(new[key]))
    changed_sources = set(result['sources_added'] + result['sources_removed'] + result['sources_changed'])
    impacted = {claim['id'] for ledger in (before, after) for claim in ledger['claims']
                if set(claim['source_ids']) & changed_sources}
    surviving = {claim['id'] for claim in after['claims']}
    result['changed'] = any(result.values())
    result['recheck_claims'] = sorted((impacted | set(result['claims_added'] + result['claims_changed'])) & surviving)
    if include_support:
        result['support_changes'] = support_changes(before, after)
    if preserve_locators is not None:
        if type(preserve_locators) is not int or preserve_locators < 1:
            raise RecordError('locator minimum must be a positive integer')

        def coverage(ledger):
            sources = {source['id']: source for source in ledger['sources']}
            return {claim['id']: locator_count(claim, sources) for claim in ledger['claims']
                    if claim['status'] == 'supported'}

        previous, current = coverage(before), coverage(after)
        result['preserve_locators'] = preserve_locators
        result['locator_losses'] = [
            {'id': key, 'before': previous[key], 'after': current[key]}
            for key in sorted(previous.keys() & current.keys())
            if previous[key] >= preserve_locators > current[key]]
    result['note'] = 'Changed source records and claim text need review; this comparison does not inspect sources or alter support status.'
    return result


def inspect_audit(report: object, target_revision: str | None = None, *, owner: str | None = None) -> dict:
    schema = load_json(ROOT / 'schemas/audit-closure.schema.json')
    shape = violations(report, schema)
    if shape:
        raise RecordError('audit report shape is invalid', masked_diagnostics(shape, schema))
    if owner is not None and (not isinstance(owner, str) or not owner.strip()
                              or owner not in {finding['owner'] for finding in report['findings']}):
        raise RecordError('owner must match a recorded finding owner')
    target = report['target_revision'] if target_revision is None else target_revision
    if not isinstance(target, str) or not target.strip():
        raise RecordError('target revision must not be blank')
    failures = check_document('audit', report)
    revision_changed = target != report['target_revision']
    queue = []
    accepted_risks = []
    outstanding_by_owner = {}
    severity_order = {'blocking': 0, 'material': 1, 'minor': 2}
    for finding in sorted(report['findings'], key=lambda item: (severity_order[item['severity']], item['id'])):
        stale = finding['disposition'] == 'resolved' and (finding['checked_revision'] != target or not finding['recheck_evidence'].strip())
        risk = finding['disposition'] == 'accepted_risk'
        prevents_pass = risk and report['recommendation'] == 'pass' and finding['severity'] in {'material', 'blocking'}
        if finding['disposition'] == 'open' or stale or prevents_pass:
            action = 'recheck-current-revision' if stale else 'address-finding'
            if prevents_pass:
                action = 'review-significant-risk'
            counts = outstanding_by_owner.setdefault(finding['owner'], {'blocking': 0, 'material': 0, 'minor': 0})
            counts[finding['severity']] += 1
            queue.append({'id': finding['id'], 'severity': finding['severity'], 'owner': finding['owner'],
                          'finding': finding['finding'], 'evidence': finding['evidence'],
                          'action': action})
        if risk:
            accepted_risks.append({'id': finding['id'], 'severity': finding['severity'], 'owner': finding['owner']})
    return {'contract_valid': not failures, 'contract_failures': failures,
            'owner_filter': owner, 'total_remediation_count': len(queue),
            'outstanding_by_owner': dict(sorted(outstanding_by_owner.items())),
            'recorded_revision': report['target_revision'], 'requested_revision': target,
            'revision_changed': revision_changed,
            'closure_ready': not failures and not revision_changed and report['recommendation'] == 'pass',
            'recommendation': report['recommendation'],
            'remediation_queue': [item for item in queue if owner is None or item['owner'] == owner],
            'accepted_risks': [item for item in accepted_risks if owner is None or item['owner'] == owner],
            'note': 'Readiness reflects supplied audit bookkeeping, not independent verification or release authority.'}


def compare_audits(before: object, after: object, *, require_tracked: bool = False,
                   fail_on_reopen: bool = False, fail_on_escalation: bool = False) -> dict:
    """Match findings by stable ID and surface the evidence that needs review."""
    # A structurally valid revise/blocked report can be compared. Duplicate
    # finding IDs make correspondence ambiguous even when each row has the right shape.
    inspections = [inspect_audit(record) for record in (before, after)]
    previous, current = ({item['id']: item for item in record['findings']} for record in (before, after))
    if len(previous) != len(before['findings']) or len(current) != len(after['findings']):
        raise RecordError('audit comparison requires unique finding IDs in each report')
    changed = []
    for key in sorted(previous.keys() & current.keys()):
        fields = sorted(field for field in previous[key] if previous[key][field] != current[key][field])
        if fields:
            changed.append({'id': key, 'fields': fields, 'previous_disposition': previous[key]['disposition'],
                            'current_disposition': current[key]['disposition']})
    # A target revision can reopen work even when the finding row is unchanged.
    earlier, later = ({row['id']: row for row in review['remediation_queue']} for review in inspections)
    def task(row):
        return {key: row[key] for key in ('id', 'owner', 'severity', 'action')}

    queue_changes = {
        'entered': [task(row) for key, row in later.items() if key not in earlier],
        'left': [dict(task(row), disposition=current[key]['disposition'] if key in current else None)
                 for key, row in earlier.items() if key not in later],
        'updated': [{'before': task(earlier[key]), 'after': task(row)} for key, row in later.items()
                    if key in earlier and task(earlier[key]) != task(row)],
    }
    tracking = {}
    if fail_on_escalation:
        ranks = {'minor': 1, 'material': 2, 'blocking': 3}
        tracking['escalated_findings'] = [
            change for change in queue_changes['updated']
            if ranks[change['after']['severity']] > ranks[change['before']['severity']]
        ]
    if fail_on_reopen:
        # Only a previously current resolution can reopen. New findings,
        # accepted risks and work already on the queue are separate decisions.
        tracking['reopened_findings'] = [
            row for row in queue_changes['entered']
            if row['id'] in previous and previous[row['id']]['disposition'] == 'resolved'
        ]
    if require_tracked:
        tracking['untracked_findings'] = [
            {key: row[key] for key in ('id', 'owner', 'severity', 'action')}
            for row in inspections[0]['remediation_queue'] if row['id'] not in current
        ]
    return {**tracking, 'remediation_changes': queue_changes,
            'findings_added': sorted(current.keys() - previous.keys()),
            'findings_removed': sorted(previous.keys() - current.keys()),
            'findings_changed': changed,
            'report_fields_changed': sorted(field for field in before if field != 'findings'
                                            and before[field] != after[field]),
            'previous_closure_ready': inspections[0]['closure_ready'],
            'current_closure_ready': inspections[1]['closure_ready'],
            'note': 'Removed findings have no recorded disposition in the new report. Review their evidence.'}


def inspect_handoff(handoff: object, response: object) -> dict:
    require_record('connect', handoff)
    require_record('connect', response)
    failures = []
    if handoff['type'] != 'handoff' or response['type'] != 'response':
        raise RecordError('supply a handoff and a response')
    for field in ('connect_version', 'correlation_id'):
        if handoff[field] != response[field]:
            failures.append(field + ' does not match')
    if handoff['from'] != response['to'] or handoff['to'] != response['from']:
        failures.append('response endpoints do not reverse the handoff endpoints')
    if handoff['message_id'] == response['message_id']:
        failures.append('response must have a distinct message ID')
    payload = response['payload']
    return {'contract_valid': not failures, 'contract_failures': failures,
            'recorded_acceptance': payload['accepted'], 'handoff_binding': 'unverified',
            'refusal_reason': payload.get('refusal_reason'), 'next_step': payload.get('next_step'),
            'note': 'Matching connection identifiers do not bind the response to this handoff. Recorded acceptance is the response claim only; it does not accept this handoff, release dependent work, authenticate senders, prevent replay or grant access.'}


def inspect_negotiation(request: object, advertised: list[str]) -> dict:
    """Apply the connect.md negotiation rules to one conforming request."""
    require_record('connect', request)
    if request['type'] != 'request':
        raise RecordError('supply a request message')
    missing, negotiated = negotiation_sets(request, advertised)
    payload = negotiate(request, advertised)
    schema = load_json(ROOT / CONNECT_CONTRACTS[request['connect_version']])
    if violations(payload, schema['$defs']['response'], root=schema):
        raise RecordError('computed response does not conform')
    return {'connect_version': request['connect_version'], 'missing': missing,
            'negotiated': negotiated, 'response_payload': payload,
            'note': 'Computes the negotiation decision only; it sends nothing and grants no permission.'}


def load_records(paths: list[Path]) -> list[object]:
    """Read several bounded JSON files, at most 256 and 8 MiB in total."""
    if len(paths) > MAX_MESSAGE_FILES:
        raise RecordError('an inspection accepts at most 256 record files')
    records, total = [], 0
    for path in paths:
        raw = read_json_bytes(path)
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise RecordError('record files exceed 8 MiB in total')
        records.append(parse_json_bytes(raw))
    return records


def inspect_connection(messages: list, advertised: list[str] | None = None, *,
                       require_closed: bool = False) -> dict:
    """Check a recorded exchange, in delivery order, against the connect.md lifecycle."""
    return connection_report(messages, check=lambda message: check_document('connect', message),
                             advertised=advertised, require_closed=require_closed)


DISPATCH_NOTE = ('A matching brief shows that the dispatched scope equals the approved plan scope. Accepted and '
                 'blocked IDs are operator assertions. The report does not authorize or start work, authenticate '
                 'senders or enforce the scope.')


def plan_scope(brief: dict) -> dict:
    """Return the brief fields that define scope; the single-value version marker is ignored."""
    return {key: value for key, value in brief.items() if key != 'role_brief_version'}


def dispatch_schedule(active: dict, parallel: int, limit: int) -> dict:
    """Model ready handoffs as equal waves without changing ownership."""
    ordered = [key for recipient in sorted(active) for key in active[recipient]]
    peak = max(map(len, active.values()), default=0)
    # Each bound is necessary. Consecutive tasks for one recipient cycle
    # through the waves, balancing that load and total load simultaneously.
    count = max((len(ordered) + parallel - 1) // parallel, (peak + limit - 1) // limit)
    return {'max_parallel': parallel, 'recipient_limit': limit,
            'waves': [ordered[index::count] for index in range(count)]}


def inspect_dispatch(plan: object, handoffs: list, accepted: list[str] | None = None, *,
                     blocked: list[str] | None = None, require_ready_batch: int | None = None,
                     recipient_limit: int | None = None, schedule: bool = False) -> dict:
    """Check dispatched handoffs against the approved routing plan.

    Each handoff binds to the assignment whose brief it carries exactly. A brief
    that matches none was changed after approval; one assignment handed to two
    recipients has two owners; and an assignment may not be dispatched before
    its dependencies are accepted or while it is blocked.
    """
    readiness = inspect_plan(plan, accepted, blocked=blocked)
    batches = readiness['ready_batches']
    if require_ready_batch is not None and (type(require_ready_batch) is not int or not batches
                                            or not 1 <= require_ready_batch <= len(batches)):
        raise RecordError('select an existing ready batch by its one-based number')
    if recipient_limit is not None and (type(recipient_limit) is not int or recipient_limit < 1):
        raise RecordError('recipient limit must be a positive integer')
    if schedule and (recipient_limit is None or readiness['max_parallel'] is None):
        raise RecordError('dispatch scheduling needs a recipient limit and plan max_parallel')
    if not isinstance(handoffs, list) or not handoffs:
        raise RecordError('supply at least one handoff')
    if len(handoffs) > MAX_CONNECTION_MESSAGES:
        raise RecordError('a dispatch inspection accepts at most 256 handoffs')
    assignments = {item['id']: item for item in plan['assignments']}
    accepted_ids, blocked_ids = set(readiness['accepted']), set(readiness['blocked'])
    failures: list[dict] = []
    observations: list[dict] = []

    def fail(position, message, text, assignment=None, **detail):
        message_id = message.get('message_id') if isinstance(message, dict) else None
        failures.append({'position': position, 'message_id': message_id if isinstance(message_id, str) else None,
                         'assignment': assignment, 'failure': text, **detail})

    report = {'contract_valid': False, 'route': plan['route'], 'dispatched': [], 'recipients': {},
              'undispatched_ready': [], 'redelivered': [], 'failure_count': 0, 'failures': [],
              'observations': observations, 'note': DISPATCH_NOTE}
    for position, message in enumerate(handoffs, 1):
        if check_document('connect', message):
            fail(position, message, 'message does not conform to its declared connect version')
        elif message['type'] != 'handoff':
            fail(position, message, 'message is not a handoff')
    if not failures:
        distinct, report['redelivered'], conflicts = distinct_messages(handoffs)
        for conflict in conflicts:
            fail(conflict['position'], handoffs[conflict['position'] - 1],
                 'message_id was delivered again with different content')
        recipients: dict[str, list[str]] = {}
        for position, message in distinct:
            scope = plan_scope(message['payload']['role_brief'])
            matches = [key for key, item in assignments.items() if json_equal(plan_scope(item['brief']), scope)]
            if not matches:
                candidates = [{'assignment': key, 'differing_fields': sorted(
                                  field for field in plan_scope(item['brief']).keys() | scope.keys()
                                  if not json_equal(plan_scope(item['brief']).get(field), scope.get(field)))}
                              for key, item in sorted(assignments.items())
                              if item['brief'].get('role') == scope.get('role')]
                fail(position, message, 'role brief matches no planned assignment', candidates=candidates)
                continue
            if len(matches) > 1:
                fail(position, message, 'role brief matches more than one planned assignment',
                     candidates=[{'assignment': key, 'differing_fields': []} for key in sorted(matches)])
                continue
            key = matches[0]
            target = message['to']
            report['dispatched'].append({'position': position, 'message_id': message['message_id'],
                                         'to': target, 'assignment': key})
            earlier = recipients.setdefault(key, [])
            if earlier and target not in earlier:
                fail(position, message, 'assignment is handed to more than one recipient', key)
            elif target in earlier:
                observations.append({'observation': 'redispatched', 'position': position,
                                     'message_id': message['message_id'], 'assignment': key})
            if target not in earlier:
                earlier.append(target)
            if key in blocked_ids:
                fail(position, message, 'assignment is dispatched while blocked', key)
            unaccepted = sorted(set(assignments[key]['depends_on']) - accepted_ids)
            if unaccepted:
                fail(position, message, 'assignment is dispatched before its dependencies are accepted', key,
                     unaccepted_dependencies=unaccepted)
            if key in accepted_ids:
                observations.append({'observation': 'already_accepted', 'position': position,
                                     'message_id': message['message_id'], 'assignment': key})
        report['recipients'] = dict(sorted(recipients.items()))
        report['undispatched_ready'] = [key for key in readiness['ready'] if key not in recipients]
        if require_ready_batch is not None:
            selected = batches[require_ready_batch - 1]
            report['batch_coverage'] = {'batch': require_ready_batch, 'assignments': selected,
                                        'missing': [key for key in selected if key not in recipients]}
        if recipient_limit is not None:
            active = {}
            for key in sorted(recipients.keys() - accepted_ids):
                for recipient in recipients[key]:
                    active.setdefault(recipient, []).append(key)
            report['recipient_load'] = {'limit': recipient_limit, 'open_assignments': dict(sorted(active.items())),
                                        'over_limit': sorted(k for k, ids in active.items() if len(ids) > recipient_limit)}
            if schedule and not failures:
                report['dispatch_schedule'] = dispatch_schedule(active, readiness['max_parallel'], recipient_limit)
    report['failure_count'] = len(failures)
    report['failures'] = failures[:MAX_CONNECTION_FAILURES]
    report['contract_valid'] = not failures
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_version_flag(parser)
    commands = parser.add_subparsers(dest='command', required=True)
    plan = commands.add_parser('plan')
    plan.add_argument('file', type=Path)
    plan.add_argument('--accepted', action='append', default=[])
    plan.add_argument('--blocked', action='append', default=[])
    plan.add_argument('--invalidate', action='append', default=[])
    capacity = commands.add_parser('capacity', help='model routing-plan capacity without starting work')
    capacity.add_argument('file', type=Path)
    capacity.add_argument('--workers', type=int)
    capacity.add_argument('--focus')
    capacity.add_argument('--accepted', action='append', default=[])
    capacity.add_argument('--blocked', action='append', default=[])
    capacity.add_argument('--invalidate', action='append', default=[], metavar='ID',
                          help='reopen an accepted assignment and its accepted dependents before scheduling')
    capacity.add_argument('--release-impact', action='store_true',
                          help='show which assignments would return if each hold alone were lifted')
    comparison = commands.add_parser('compare-plans')
    comparison.add_argument('before', type=Path)
    comparison.add_argument('after', type=Path)
    comparison.add_argument('--explain-rechecks', action='store_true',
                            help='trace changed assignments and plan fields behind the recheck queue')
    comparison.add_argument('--capacity-impact', action='store_true',
                            help='compare remaining unit-wave schedules after carrying unaffected work')
    comparison.add_argument('--max-task-delay', type=int, metavar='WAVES',
                            help='exit 1 if a surviving assignment finishes more than this many waves later')
    comparison.add_argument('--accepted', action='append', default=[], metavar='ID',
                            help='carry forward an acceptance from the earlier plan only if unaffected')
    evidence_comparison = commands.add_parser('compare-evidence')
    evidence_comparison.add_argument('before', type=Path)
    evidence_comparison.add_argument('after', type=Path)
    evidence_comparison.add_argument('--fail-on-support-loss', action='store_true',
                                     help='exit 1 if a previously supported claim was removed or lost support')
    evidence_comparison.add_argument('--preserve-locators', type=int, metavar='N',
                                     help='flag still-supported claims that fall below N distinct locations')
    evidence_comparison.add_argument('--require-stable-claim', action='append', default=[], metavar='ID',
                                     help='require this supported claim and its sources to be unchanged')
    evidence = commands.add_parser('evidence')
    evidence.add_argument('file', type=Path)
    evidence.add_argument('--changed-source', action='append', default=[])
    evidence.add_argument('--require-claim', action='append', default=[], metavar='ID',
                          help='require this claim to have recorded support and no flagged sources, repeat for each')
    evidence.add_argument('--require-current', action='store_true',
                          help='exit 1 unless there is at least one source and every recorded date is current')
    evidence.add_argument('--min-locators', type=int, metavar='N',
                          help='require N distinct source locators for each selected claim')
    evidence.add_argument('--expiring-within', type=int, metavar='DAYS',
                          help='list currently dated sources that become stale within this many days')
    evidence.add_argument('--require-through', metavar='DD-MM-YYYY',
                          help='require selected claims to stay current through the handoff date')
    evidence.add_argument('--as-of')
    evidence.add_argument('--max-age-days', type=int)
    audit = commands.add_parser('audit')
    audit.add_argument('file', type=Path)
    audit.add_argument('--target-revision')
    audit.add_argument('--owner')
    audit.add_argument('--require-clear', action='store_true',
                       help='exit 1 if the selected owner still has remediation work')
    audit.add_argument('--require-ready', action='store_true', help='exit 1 unless the full report is closure-ready')
    audit_comparison = commands.add_parser('compare-audits', help='compare findings in two local audit reports')
    audit_comparison.add_argument('before', type=Path)
    audit_comparison.add_argument('after', type=Path)
    audit_comparison.add_argument('--require-tracked', action='store_true',
                                  help='exit 1 if an earlier remediation item disappeared without a disposition')
    audit_comparison.add_argument('--fail-on-escalation', action='store_true',
                                  help='exit 1 when a continuing remediation item rises in severity')
    audit_comparison.add_argument('--fail-on-reopen', action='store_true',
                                  help='exit 1 when a resolved finding returns to the remediation queue')
    handoff = commands.add_parser('handoff')
    handoff.add_argument('handoff', type=Path)
    handoff.add_argument('response', type=Path)
    negotiation = commands.add_parser('negotiate', help='compute the response a connect request is owed')
    negotiation.add_argument('request', type=Path)
    negotiation.add_argument('--advertise', action='append', default=[],
                             help='a capability the Orchestrator advertises; repeat for each')
    connection = commands.add_parser(
        'connection', help='check a recorded connect exchange, in delivery order, against the lifecycle rules')
    connection.add_argument('messages', type=Path, nargs='+', metavar='MESSAGE',
                            help='connect message files in delivery order (at most 256, 8 MiB in total)')
    connection.add_argument('--advertise', action='append', default=None, metavar='TOKEN',
                            help='a capability the Orchestrator advertised; repeat for each to also check '
                                 'the response against the negotiation rules')
    connection.add_argument('--require-closed', action='store_true',
                            help='also require the exchange to end in a refusal or a result')
    dispatch = commands.add_parser(
        'dispatch', help='check dispatched handoffs against the approved routing plan')
    dispatch.add_argument('plan', type=Path, help='the approved routing plan')
    dispatch.add_argument('handoffs', type=Path, nargs='+', metavar='HANDOFF',
                          help='connect handoff files (at most 256, 8 MiB in total)')
    dispatch.add_argument('--require-ready-batch', type=int, metavar='N',
                          help='require handoffs for every assignment in one numbered ready batch (first is 1)')
    dispatch.add_argument('--recipient-limit', type=int, metavar='N',
                          help='limit distinct unaccepted assignments per recipient')
    dispatch.add_argument('--schedule', action='store_true',
                          help='model waves for open handoffs using --recipient-limit and the plan parallel limit')
    dispatch.add_argument('--accepted', action='append', default=[],
                          help='an assignment whose output the operator accepted; repeat for each')
    dispatch.add_argument('--blocked', action='append', default=[],
                          help='an assignment the operator holds as blocked; repeat for each')
    args = parser.parse_args()
    try:
        if args.command == 'compare-plans':
            before, after = load_json(args.before), load_json(args.after)
            result = compare_plans(before, after, explain_rechecks=args.explain_rechecks)
            accepted, carried = set(), set()
            if args.accepted:
                previous = inspect_plan(before, args.accepted)
                accepted = set(previous['accepted'])
                removed = accepted.intersection(result['assignments_removed'])
                reopened = accepted.intersection(result['recheck_assignments'])
                result['removed_acceptances'] = sorted(removed)
                result['reopened_acceptances'] = sorted(reopened)
                carried = accepted - removed - reopened
                result['current_plan'] = inspect_plan(after, sorted(carried))
            if args.capacity_impact or args.max_task_delay is not None:
                impact = capacity_impact(before, after, accepted, carried)
                result['capacity_impact'] = impact
            if args.max_task_delay is not None:
                if args.max_task_delay < 0:
                    raise RecordError('maximum task delay must be nonnegative')
                # An accepted output was available at wave zero. A new
                # assignment has no earlier delivery to measure against.
                previous = {**dict.fromkeys(accepted, 0), **impact['before']['finish_wave']}
                current = impact['after']['finish_wave']
                result['max_task_delay'] = args.max_task_delay
                result['task_delays'] = [
                    {'id': key, 'before': previous[key], 'after': current[key],
                     'delay': current[key] - previous[key]}
                    for key in sorted(previous.keys() & current.keys())
                    if current[key] - previous[key] > args.max_task_delay]
        elif args.command == 'capacity':
            result = inspect_capacity(load_json(args.file), accepted=args.accepted, blocked=args.blocked,
                                      workers=args.workers, focus=args.focus,
                                      invalidate=args.invalidate, release_impact=args.release_impact)
        elif args.command == 'compare-evidence':
            before, after = load_json(args.before), load_json(args.after)
            result = compare_evidence(before, after, include_support=args.fail_on_support_loss,
                                      preserve_locators=args.preserve_locators)
            if args.require_stable_claim:
                inspection = inspect_evidence(after, result['sources_changed'] + result['sources_added'],
                                              required_claims=args.require_stable_claim)
                recheck = set(result['recheck_claims'])
                result['required_claims'] = [
                    {**row, 'needs_recheck': row['id'] in recheck,
                     'ready': row['ready'] and row['id'] not in recheck}
                    for row in inspection['required_claims']
                ]
        elif args.command == 'evidence':
            if args.require_current and (args.as_of is None or args.max_age_days is None):
                raise RecordError('requiring current evidence needs an explicit date and maximum age')
            result = inspect_evidence(load_json(args.file), args.changed_source,
                                      as_of=args.as_of, max_age_days=args.max_age_days,
                                      required_claims=args.require_claim, min_locators=args.min_locators,
                                      expiring_within=args.expiring_within, require_through=args.require_through)
        elif args.command == 'compare-audits':
            result = compare_audits(load_json(args.before), load_json(args.after),
                                    require_tracked=args.require_tracked, fail_on_reopen=args.fail_on_reopen,
                                    fail_on_escalation=args.fail_on_escalation)
        elif args.command == 'audit':
            if args.require_clear and args.owner is None:
                raise RecordError('checking personal remediation requires an owner')
            result = inspect_audit(load_json(args.file), args.target_revision, owner=args.owner)
        elif args.command == 'handoff':
            result = inspect_handoff(load_json(args.handoff), load_json(args.response))
        elif args.command == 'negotiate':
            result = inspect_negotiation(load_json(args.request), args.advertise)
        elif args.command == 'dispatch':
            result = inspect_dispatch(load_json(args.plan), load_records(args.handoffs), args.accepted,
                                      blocked=args.blocked, require_ready_batch=args.require_ready_batch,
                                      recipient_limit=args.recipient_limit, schedule=args.schedule)
        elif args.command == 'connection':
            result = inspect_connection(load_records(args.messages), args.advertise,
                                        require_closed=args.require_closed)
        else:
            result = inspect_plan(load_json(args.file), args.accepted, blocked=args.blocked, invalidate=args.invalidate)
        ok = result.get('contract_valid', True) and not result.get('untracked_findings')
        if args.command == 'compare-audits':
            ok = ok and not result.get('reopened_findings') and not result.get('escalated_findings')
        if args.command == 'compare-plans':
            ok = ok and not result.get('task_delays')
        if args.command == 'dispatch':
            ok = ok and not result.get('batch_coverage', {}).get('missing')
            ok = ok and not result.get('recipient_load', {}).get('over_limit')
        if args.command == 'audit':
            if args.require_clear:
                ok = ok and not result['remediation_queue']
            if args.require_ready:
                ok = ok and result['closure_ready']
        if args.command == 'evidence' and args.require_current:
            freshness = result['freshness']
            ok = bool(result['source_claims']) and not any(freshness[k] for k in
                        ('stale_sources', 'future_sources', 'unknown_date_sources'))
            result['all_source_dates_current'] = ok
        ok = ok and not result.get('refresh_plan') and not result.get('locator_losses')
        if 'required_claims' in result:
            ok = ok and all(row['ready'] for row in result['required_claims'])
        if args.command == 'compare-evidence' and args.fail_on_support_loss:
            changes = result['support_changes']
            ok = ok and not changes['removed'] and not changes['downgraded']
        rendered = json.dumps({'ok': ok, 'inspection': result}, indent=2, allow_nan=False)
    except RecordError as exc:
        # A named rule failed. The reason and masked diagnostics are fixed text.
        print(json.dumps({'ok': False, 'error': GENERIC_ERROR, **exc.details()}))
        return 1
    except (OSError, ValueError, RecursionError, OverflowError):
        print(json.dumps({'ok': False, 'error': GENERIC_ERROR}))
        return 1
    print(rendered)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
