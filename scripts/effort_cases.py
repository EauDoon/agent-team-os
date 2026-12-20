"""Scenario-local, append-only decisions about collective effort discrepancies."""
import hashlib
import json
from datetime import datetime, timezone

if __package__:
    from .planning_model import short_text
    from .workflows import RecordError
else:
    from planning_model import short_text
    from workflows import RecordError

FORMAT = 3
SCHEMA = """CREATE TABLE effort_case_events (
    scenario TEXT NOT NULL, case_key TEXT NOT NULL, stage INTEGER NOT NULL CHECK(stage IN (0,1)),
    body TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(scenario,case_key,stage))"""


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(text):
    return hashlib.sha256(text.encode('ascii')).hexdigest()


def proof(study):
    inputs = {key: study[key] for key in ('workers', 'role_caps', 'outages')}
    inputs['increments'] = [{k: v for k, v in row.items() if k != 'placement'}
                            for row in study['increments']]
    return {'status': study['status'], 'required': study['required'],
            'maximum_placeable': study.get('maximum_placeable', 0), 'shortfall': study.get('shortfall', 0),
            'inputs_sha256': checksum(encoded(inputs)), 'cohort_sha256': study['cohort_sha256']}


def checkpoint(row):
    return row['source_scenario'], row['report_revision'], row['assignment']


def adjustments(opened, current):
    affected = []
    for row in [*current['increments'], *current['zeroed_checkpoints']]:
        original = opened.get(checkpoint(row))
        previous = original['effort'] if original else 0
        if previous != row['effort']:
            affected.append({'assignment': row['assignment'], 'source_scenario': row['source_scenario'],
                             'report_revision': row['report_revision'], 'before': previous, 'after': row['effort'],
                             'effective_report': row['effective_report']})
    return affected


def cases(db, scenario, key=None):
    result = {}
    if db.execute('PRAGMA user_version').fetchone()[0] < FORMAT:
        return result
    query = 'SELECT case_key, stage, body, digest FROM effort_case_events WHERE scenario=?'
    params = (scenario,)
    if key is not None:
        query += ' AND case_key=?'
        params += (key,)
    for row in db.execute(query + ' ORDER BY case_key,stage', params):
        name = row['case_key']
        if checksum(row['body']) != row['digest']:
            raise RecordError('case event checksum mismatch')
        event = json.loads(row['body'])
        status = event['status']
        if event['scenario'] != scenario or event['key'] != name:
            raise RecordError('case event identity mismatch')
        if row['stage'] == 0 and status == 'open':
            result[name] = {'status': status, 'opening': event}
        elif row['stage'] == 1 and name in result and status in ('resolved', 'withdrawn'):
            result[name].update(status=status, ending=event)
        else:
            raise RecordError('invalid case event sequence')
    return result


def ensure_schema(db):
    if db.execute('PRAGMA user_version').fetchone()[0] < FORMAT:
        db.execute(SCHEMA)
        db.execute(f'PRAGMA user_version={FORMAT}')


def append(db, args, head, status, **fields):
    actor = short_text(args.actor, 'actor')
    reason = short_text(args.reason, 'reason')
    event = dict(scenario=args.scenario, key=args.key, status=status, actor=actor, reason=reason,
                 plan_revision=head, recorded=datetime.now(timezone.utc).isoformat(), **fields)
    ensure_schema(db)
    body = encoded(event)
    db.execute('INSERT INTO effort_case_events VALUES (?,?,?,?,?)',
               (args.scenario, args.key, 0 if status == 'open' else 1, body, checksum(body)))
    return {'event': event}


def review(key, entry, study, as_of):
    opening = entry['opening']
    evidence, calendar = opening['evidence_revision'], opening['calendar_revision']
    original = study(evidence, calendar, None)
    if original['status'] != 'shortfall' or proof(original) != opening['proof']:
        # Historical openings used the earliest stated finish even when a
        # later amendment corrected it. Reproduce that exact receipt only for
        # the opening check. Current reviews always use the corrected bounds.
        original = study(evidence, calendar, None, legacy_bounds=True)
        if original['status'] != 'shortfall' or proof(original) != opening['proof']:
            raise RecordError('original discrepancy no longer matches the opening evidence')
    opened_rows = {checkpoint(row): row for row in original['increments']}
    result = study(as_of, calendar, evidence, opened_rows)
    if result['status'] != 'scope_limit' and result['cohort_sha256'] != opening['proof']['cohort_sha256']:
        raise RecordError('original checkpoint cohort differs from opening evidence')
    changes = adjustments(opened_rows, result) if result['status'] != 'scope_limit' else None
    eligible = result['status'] in ('fits', 'no_reported_effort')
    return {'key': key, 'case_status': entry['status'], 'evidence_revision': evidence,
            'as_of': as_of, 'calendar_revision': calendar, 'eligible_evidence': eligible,
            'adjustments': changes, 'study': result}


def follow_up(db, args, head, study):
    """Apply one evidence revision to current journal decisions, without combining cohorts."""
    as_of = head if args.as_of is None else args.as_of
    if not 1 <= as_of <= head:
        raise RecordError('choose an evidence revision between 1 and the current planning revision')
    resolved = args.case_action == 'recurrences'
    fits, short = ('still_fits', 'returned') if resolved else ('eligible', 'shortfall')
    counts = {fits: 0, short: 0, 'inconclusive': 0}
    rows = []
    for key, entry in cases(db, args.scenario).items():
        if entry['status'] != ('resolved' if resolved else 'open'):
            continue
        opening = entry['opening']
        if opening['plan_revision'] > as_of or (resolved and entry['ending']['plan_revision'] >= as_of):
            continue
        checked = review(key, entry, study, as_of)
        result = checked['study']
        if checked['eligible_evidence']:
            decision = fits
        elif result['status'] == 'shortfall':
            decision = short
        else:
            decision = 'inconclusive'
        counts[decision] += 1
        values = proof(result) if decision != 'inconclusive' else {}
        rows.append({'key': key, 'owner': opening['owner'], 'case_status': entry['status'],
                     'evidence_revision': checked['evidence_revision'],
                     'calendar_revision': checked['calendar_revision'],
                     'opened_revision': opening['plan_revision'],
                     'resolved_revision': entry['ending']['plan_revision'] if resolved else None,
                     'decision': decision, 'status': result['status'],
                     'required': values.get('required'), 'maximum_placeable': values.get('maximum_placeable'),
                     'shortfall': values.get('shortfall')})
    return {'scenario': args.scenario, 'as_of': as_of, 'head': head, 'counts': counts, 'cases': rows}


def run(db, args, head, study):
    action = args.case_action
    if action in ('triage', 'recurrences'):
        return follow_up(db, args, head, study)
    if action == 'list':
        rows = cases(db, args.scenario)
        return {'scenario': args.scenario, 'cases': [
            {'key': key, 'owner': entry['opening']['owner'], 'status': entry['status'],
             'opening_shortfall': entry['opening']['proof']['shortfall']}
            for key, entry in rows.items() if args.status == 'all' or args.status == entry['status']]}
    key = short_text(args.key, 'case key')
    if action in ('open', 'close', 'withdraw') and args.expect != head:
        raise RecordError('stale planning revision; inspect the latest scenario before recording a case event')
    entry = cases(db, args.scenario, key).get(key)
    if action == 'open':
        if entry:
            raise RecordError('case key already used in this scenario')
        owner = short_text(args.owner, 'owner')
        evidence, calendar = args.evidence_revision, args.calendar_revision
        original = study(evidence, calendar, None)
        if original['status'] != 'shortfall':
            raise RecordError('opening requires a proved positive shortfall')
        current = original if head == evidence else study(head, calendar, evidence)
        if current['status'] != 'shortfall':
            raise RecordError('original cohort must still have a proved shortfall at the current revision')
        original_proof = proof(original)
        for existing in cases(db, args.scenario).values():
            opened = existing['opening']
            if existing['status'] == 'open' and opened['proof'] == original_proof:
                raise RecordError('an open case already covers this cohort and calendar')
        return append(db, args, head, 'open', owner=owner, evidence_revision=evidence,
                      calendar_revision=calendar, proof=original_proof, opening_review=proof(current))
    if entry is None:
        raise RecordError('unknown case in selected scenario')
    if action == 'show':
        return {'case': entry}
    if action != 'review' and entry['status'] != 'open':
        raise RecordError('case already has a terminal decision')
    if action == 'withdraw':
        return append(db, args, head, 'withdrawn')
    as_of = getattr(args, 'as_of', None)
    checked = review(key, entry, study, head if as_of is None else as_of)
    if action == 'review':
        return checked
    result, changes = checked['study'], checked['adjustments']
    eligible = checked['eligible_evidence']
    evidence, calendar = checked['evidence_revision'], checked['calendar_revision']
    if not eligible:
        raise RecordError('closure requires a reconciled original cohort under the opening calendar')
    disposition = 'corrected_to_zero' if result['status'] == 'no_reported_effort' else 'verified_fit'
    return append(db, args, head, 'resolved', disposition=disposition,
                  evidence_revision=evidence, calendar_revision=calendar, proof=proof(result), adjustments=changes)


def arguments(parser):
    sub = parser.add_subparsers(dest='case_action', required=True)
    listing = sub.add_parser('list', help='list scenario cases, open by default')
    listing.add_argument('--status', choices=('open', 'resolved', 'withdrawn', 'all'), default='open')
    for name, help_text in (('triage', 'check current open cases for closure eligibility'),
                            ('recurrences', 'look for shortages after a recorded resolution')):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument('--as-of', type=int, help='planning evidence revision, defaults to the latest')
    for action in ('open', 'show', 'review', 'close', 'withdraw'):
        cmd = sub.add_parser(action)
        cmd.add_argument('key')
        if action == 'open':
            cmd.add_argument('--owner', required=True)
            cmd.add_argument('--evidence-revision', required=True, type=int)
            cmd.add_argument('--calendar-revision', required=True, type=int)
        if action == 'review':
            cmd.add_argument('--as-of', type=int, help='replay cohort at this planning revision')
        if action in ('open', 'close', 'withdraw'):
            cmd.add_argument('--expect', type=int, required=True)
            cmd.add_argument('--actor', required=True)
            cmd.add_argument('--reason', required=True)
