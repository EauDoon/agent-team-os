#!/usr/bin/env python3
"""Save and compare local capacity plans. All commands operate on planning data only."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .inspect_records import downstream, inspect_plan
    from .author import write_new_text
    from .check import MAX_BYTES, load_json_snapshot
    from .effort_reconciliation import MAX_INCREMENTS, reconcile
    from .commitment_outcomes import commitment_outcomes, compare_outcomes
    from . import effort_cases, review_handoff
    from .deadline_check import deadline_check, deadline_staffing, settled_target, target_timing
    from .deadline_extension import deadline_extension, deadline_relief, deadline_shift
    from .planning_model import (assignments_by_id, change, compare, flag_rechecks, forecast, initial_state,
                                 observe, open_holds, planning_roles, review_rechecks, review_transfer, short_text)
    from .version import add_version_flag
    from .workflows import RecordError
else:
    from inspect_records import downstream, inspect_plan
    from author import write_new_text
    from check import MAX_BYTES, load_json_snapshot
    from effort_reconciliation import MAX_INCREMENTS, reconcile
    from commitment_outcomes import commitment_outcomes, compare_outcomes
    import effort_cases
    import review_handoff
    from deadline_check import deadline_check, deadline_staffing, settled_target, target_timing
    from deadline_extension import deadline_extension, deadline_relief, deadline_shift
    from planning_model import (assignments_by_id, change, compare, flag_rechecks, forecast, initial_state,
                                 observe, open_holds, planning_roles, review_rechecks, review_transfer, short_text)
    from version import add_version_flag
    from workflows import RecordError


APP_ID = 0x41545032
LEGACY_FORMAT = 1
OBSERVATION_FORMAT = 2
ROLE_TRANSFER_FORMAT = 4
RECALL_FORMAT = 5
SCHEMA = """CREATE TABLE revisions (
    scenario TEXT NOT NULL, revision INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
    operation TEXT NOT NULL, detail TEXT NOT NULL, recorded TEXT NOT NULL, digest TEXT NOT NULL,
    snapshot TEXT NOT NULL, PRIMARY KEY (scenario, revision))"""
MUTATIONS = ('apply-estimates', 'apply-resolve', 'apply-staffing', 'effort', 'workers', 'staff', 'outage', 'deadline', 'accept', 'retract',
             'depend', 'open', 'resolve', 'restore', 'remove-outage', 'clear-deadline',
             'observe', 'amend')


def encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(text):
    return hashlib.sha256(text.encode('ascii')).hexdigest()


def scenario_name(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
        raise RecordError('scenario name must use 1 to 64 ASCII letters, digits, hyphens or underscores')
    return value


def append(db, name, revision, args, state, detail, *, operation=None):
    body = encode(state)
    checksum = digest(body)
    db.execute('INSERT INTO revisions VALUES (?,?,?,?,?,?,?,?,?)',
               (name, revision, short_text(args.actor, 'actor'), short_text(args.reason, 'reason'),
                operation or args.command, encode(detail), datetime.now(timezone.utc).isoformat(), checksum, body))
    return {'scenario': name, 'revision': revision, 'sha256': checksum}


def initialize(args):
    plan, source = load_json_snapshot(args.plan)
    state = initial_state(plan, source)
    # Build the entire database beside the target. Publish only a committed database
    # with an exclusive hard link. Concurrent inits cannot replace each other.
    with tempfile.TemporaryDirectory(dir=args.database.parent) as tmp:
        stage = Path(tmp) / 'workspace.sqlite'
        with closing(sqlite3.connect(stage)) as db, db:
            db.execute(f'PRAGMA application_id={APP_ID}')
            db.execute(f'PRAGMA user_version={LEGACY_FORMAT}')
            db.execute(SCHEMA)
            receipt = append(db, args.scenario, 1, args, state, {'source_sha256': source})
        try:
            os.link(stage, args.database)
        except FileExistsError:
            raise RecordError('workspace target already exists') from None
    return receipt


@contextmanager
def transaction(path, write):
    if path.is_symlink() or not path.is_file():
        raise RecordError('workspace must be an existing regular local database')
    uri = path.resolve().as_uri() + ('?mode=rw' if write else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        if (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID or
                db.execute('PRAGMA user_version').fetchone()[0] not in (LEGACY_FORMAT, OBSERVATION_FORMAT, effort_cases.FORMAT, ROLE_TRANSFER_FORMAT, RECALL_FORMAT)):
            raise RecordError('unrecognized planning workspace format')
        yield db
        db.commit()


def backup_workspace(source, output):
    """Capture one committed snapshot, then check the standalone copy before publication."""
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'backup.sqlite'
        with transaction(source, False) as db, closing(sqlite3.connect(stage)) as copy:
            db.backup(copy)
            # Even a WAL source must restore from just the one published file.
            if copy.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
                raise RecordError('could not prepare a standalone backup')

        with transaction(stage, False) as copy:
            if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RecordError('backup failed SQLite verification')
            version = copy.execute('PRAGMA user_version').fetchone()[0]
            heads = {}
            for row in copy.execute('SELECT scenario, revision, snapshot, digest FROM revisions '
                                    'ORDER BY scenario, revision'):
                name = scenario_name(row['scenario'])
                if row['revision'] != heads.get(name, 0) + 1:
                    raise RecordError('missing revision in backup history')
                if digest(row['snapshot']) != row['digest']:
                    raise RecordError('stored snapshot checksum mismatch')
                heads[name] = row['revision']
            if not heads:
                raise RecordError('no scenarios to back up')
            if version >= effort_cases.FORMAT:
                for row in copy.execute('SELECT DISTINCT scenario FROM effort_case_events'):
                    if row['scenario'] not in heads:
                        raise RecordError('case journal references a missing scenario')
            cases = sum(len(effort_cases.cases(copy, name)) for name in heads)

        # Leftover recovery files at a reused name could change the copy on first open.
        if any(Path(str(output) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
            raise RecordError('backup target has SQLite companion files, choose a new name')
        try:
            os.link(stage, output)
        except FileExistsError:
            raise RecordError('backup target already exists') from None
    return {'workspace_format': version, 'effort_cases': cases,
            'scenarios': [{'scenario': name, 'revision': head} for name, head in heads.items()]}


def load(db, name, revision=None):
    scenario_name(name)
    if revision is not None and (type(revision) is not int or not 1 <= revision < 2**63):
        raise RecordError('revision must be a positive SQLite integer')
    query = 'SELECT revision, snapshot, digest FROM revisions WHERE scenario=?'
    params = (name,)
    if revision is not None:
        query += ' AND revision=?'
        params += (revision,)
    row = db.execute(query + ' ORDER BY revision DESC LIMIT 1', params).fetchone()
    if not row:
        raise RecordError('unknown scenario or revision')
    if digest(row['snapshot']) != row['digest']:
        raise RecordError('stored snapshot checksum mismatch')
    return row['revision'], json.loads(row['snapshot'])


def handoff_part(db, args, first, last):
    rows = db.execute('SELECT revision, operation, detail, snapshot, digest FROM revisions '
                      'WHERE scenario=? AND revision BETWEEN ? AND ? ORDER BY revision',
                      (args.scenario, first, last))
    frames = []
    format_name = review_handoff.FORMAT
    for row in rows:
        if digest(row['snapshot']) != row['digest']:
            raise RecordError('stored snapshot checksum mismatch')
        state = json.loads(row['snapshot'])
        if 'role_catalog' in state and format_name != review_handoff.RECALL_FORMAT:
            format_name = review_handoff.TRANSFER_FORMAT
        expected = review_handoff.result_view(forecast(state))
        frame = {'revision': row['revision'], 'decision': row['operation'],
                 'inputs': review_handoff.project(state), 'forecast_sha256': digest(encode(expected))}
        if row['operation'] == 'recall-signoff':
            format_name = review_handoff.RECALL_FORMAT
            aliases = {item['assignment']: item['task'] for item in review_handoff.alias_map(state)['tasks']}
            cohort = checked_recall(db, args.scenario, row['revision'], json.loads(row['detail']), state)
            frame['recalled_tasks'] = sorted(aliases[key] for key in cohort)
        frames.append(frame)
    if len(frames) != last - first + 1:
        raise RecordError('selected scenario or revision range is incomplete')
    document = {'format': format_name, 'frames': frames}
    content = encode(document) + '\n'
    # Check each part before publication. The archive can split a large part further.
    review_handoff.verify_document(document)
    return content, {'from_revision': first, 'revision': last, 'frames': len(frames), 'sha256': digest(content)}


def handoff(db, args):
    first, last = args.from_revision, args.revision
    limit = 256 if args.archive else review_handoff.MAX_FRAMES
    if not 1 <= first <= last < 2**63 or last - first >= limit:
        raise RecordError(f'select 1 to {limit} contiguous positive revisions')
    if not args.archive:
        content, receipt = handoff_part(db, args, first, last)
        if len(content) > MAX_BYTES:
            raise RecordError('handoff exceeds 1 MiB; select a shorter revision range')
        write_new_text(args.output, content)
        return receipt

    parts = []
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        stage = Path(tmp) / 'handoffs.zip'
        with zipfile.ZipFile(stage, 'x') as archive:
            start = first
            while start <= last:
                end = min(last, start + review_handoff.MAX_FRAMES - 1)
                while True:
                    content, receipt = handoff_part(db, args, start, end)
                    if len(content) <= MAX_BYTES:
                        break
                    if start == end:
                        raise RecordError('one revision exceeds the handoff size limit')
                    end = (start + end) // 2
                if parts:
                    # Check transitions across file boundaries as well as within each file.
                    handoff_part(db, args, start - 1, start)
                filename = f'handoff-{start}-{end}.json'
                archive.writestr(zipfile.ZipInfo(filename), content.encode('ascii'))
                parts.append({'file': filename, **receipt})
                start = end + 1
        with stage.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        try:
            os.link(stage, args.output)
        except FileExistsError:
            raise RecordError('archive target already exists') from None
    return {'from_revision': first, 'revision': last, 'frames': last - first + 1,
            'parts': parts, 'sha256': checksum}


def acceptance_items(state, tasks, cohort):
    """Use the same evidence and blocker checks for discovery and signoff."""
    accepted = set(state['accepted'])
    holds = sorted(open_holds(state))
    before = inspect_plan(state['plan'], sorted(accepted), blocked=holds)
    held = set(before['blocked']) | set(before['blocked_dependents'])
    items = {}
    for key in cohort:
        task = tasks[key]
        observation = state.get('observations', {}).get(key)
        missing = sorted(set(task['depends_on']) - accepted)
        blockers = []
        if key in accepted:
            blockers.append('already_accepted')
        if key in held:
            blockers.append('held')
        if missing:
            blockers.append('unaccepted_prerequisites')
        if observation is None:
            blockers.append('no_observation')
        else:
            if observation['remaining']:
                blockers.append('unfinished')
            if observation['needs_recheck']:
                blockers.append('needs_recheck')
        items[key] = {'output': task['output'], 'output_contract': task['brief']['output_contract'],
                      'evidence_required': task['brief']['evidence'], 'observation': observation,
                      'observation_sha256': digest(encode(observation)) if observation else None,
                      'unaccepted_prerequisites': missing, 'blockers': blockers}

    return items, accepted, holds, before


def acceptance_queue(state):
    tasks = assignments_by_id(state)
    completed = sorted(k for k, row in state.get('observations', {}).items()
                       if not row['remaining'] and k not in state['accepted'])
    items, accepted, holds, before = acceptance_items(state, tasks, completed)
    blocked = {key: item['blockers'] for key, item in items.items() if item['blockers']}
    eligible = [key for key in completed if key not in blocked]
    releases = {}
    for key in eligible:
        after = inspect_plan(state['plan'], sorted(accepted | {key}), blocked=holds)
        releases[key] = sorted(set(after['ready']) - set(before['ready']))
    return {'eligible': eligible, 'blocked': blocked, 'releases': releases}


def signoff_for(state, name, revision, target):
    tasks = assignments_by_id(state)
    if target not in tasks or target in state['accepted']:
        raise RecordError('select a known unaccepted downstream task')
    required = sorted(set(tasks[target]['depends_on']) - set(state['accepted']))
    review = None
    if len(required) >= 2:
        review = review_acceptance(state, name, revision, required)
        status = review['status']
    elif required:
        items, _, _, _ = acceptance_items(state, tasks, required)
        status = 'blocked' if items[required[0]]['blockers'] else 'single'
    else:
        status = 'no_pending_prerequisites'
    return {'target': target, 'required': required, 'status': status, 'review': review,
            'target_released': bool(review and target in review['newly_dependency_ready'])}


def review_acceptance(state, name, revision, selected):
    """Review output evidence and dependency readiness at one immutable snapshot."""
    cohort = sorted(selected)
    if not 2 <= len(cohort) <= 64 or len(set(cohort)) != len(cohort):
        raise RecordError('select 2 to 64 distinct assignments for a collective signoff')
    tasks = {task['id']: task for task in state['plan']['assignments']}
    if not set(cohort) <= tasks.keys():
        raise RecordError('unknown assignment in collective signoff')

    items, accepted, holds, before = acceptance_items(state, tasks, cohort)
    ready = all(not item['blockers'] for item in items.values())
    released = []
    if ready:
        after = inspect_plan(state['plan'], sorted(accepted | set(cohort)), blocked=holds)
        released = sorted(set(after['ready']) - set(before['ready']))
    review = {'scenario': name, 'reviewed_revision': revision, 'snapshot_sha256': digest(encode(state)),
              'acceptance_wave': state.get('through_wave', 0), 'items': items,
              'newly_dependency_ready': released, 'status': 'ready' if ready else 'blocked'}
    return {**review, 'review_sha256': digest(encode(review))}


def apply_signoff(state, review):
    cohort = sorted(review['items'])
    state['accepted'] = sorted(set(state['accepted']) | set(cohort))
    state.setdefault('accepted_wave', {}).update(dict.fromkeys(cohort, review['acceptance_wave']))
    detail = {'decision': 'accept-batch', 'reviewed_revision': review['reviewed_revision'],
              'snapshot_sha256': review['snapshot_sha256'], 'review_sha256': review['review_sha256'],
              'acceptance_wave': review['acceptance_wave'], 'newly_dependency_ready': review['newly_dependency_ready'],
              'observation_sha256': {key: item['observation_sha256'] for key, item in review['items'].items()}}
    return detail


def signoff_lineage(db, name, revision, source, source_revision, cohort):
    """Follow effective snapshots, excluding discarded stretches after restores."""
    visited = {name}
    superseded = set()
    while (name, revision) != (source, source_revision):
        if name == source and revision < source_revision:
            return None
        _, current = load(db, name, revision)
        superseded.update(cohort - set(current['accepted']))
        event = db.execute('SELECT operation, detail FROM revisions WHERE scenario=? AND revision=?',
                           (name, revision)).fetchone()
        operation = event['operation']
        if operation in ('fork', 'restore'):
            origin = json.loads(event['detail'])
            target = origin['from_revision']
            parent = name if operation == 'restore' else scenario_name(origin['from_scenario'])
            if (type(target) is not int or target < 1 or
                    (operation == 'restore' and target >= revision) or
                    (operation == 'fork' and (revision != 1 or parent in visited))):
                raise RecordError('invalid origin in signoff history')
            _, inherited = load(db, parent, target)
            if encode(current) != encode(inherited):
                raise RecordError('signoff history origin differs from its recorded snapshot')
            visited.add(parent)
            name, revision = parent, target
        elif revision == 1:
            return None
        else:
            revision -= 1
    return sorted(superseded)


def review_recall(db, name, revision, state, source, source_revision):
    _, signed = load(db, source, source_revision)
    event = db.execute('SELECT operation, detail FROM revisions WHERE scenario=? AND revision=?',
                       (source, source_revision)).fetchone()
    receipt = json.loads(event['detail'])
    if (source_revision < 2 or event['operation'] != 'accept' or not isinstance(receipt, dict)
            or receipt.get('decision') != 'accept-batch'):
        raise RecordError('select the revision of a recorded collective signoff')
    _, prior = load(db, source, source_revision - 1)
    cohort = set(signed['accepted']) - set(prior['accepted'])
    original = review_acceptance(prior, source, source_revision - 1, cohort)
    if (original['status'] != 'ready' or encode(apply_signoff(prior, original)) != encode(receipt)
            or encode(prior) != encode(signed)):
        raise RecordError('collective signoff receipt does not match its reviewed evidence and effect')

    superseded = signoff_lineage(db, name, revision, source, source_revision, cohort)
    status = 'outside_lineage' if superseded is None else 'superseded' if superseded else 'ready'
    affected = downstream(assignments_by_id(state), cohort) if status == 'ready' else set()
    observations = state.get('observations', {})
    review = {'scenario': name, 'reviewed_revision': revision, 'snapshot_sha256': digest(encode(state)),
              'source_scenario': source, 'signoff_revision': source_revision,
              'source_review_sha256': original['review_sha256'], 'source_snapshot_sha256': digest(encode(signed)),
              'cohort': sorted(cohort), 'superseded_members': superseded or [], 'status': status,
              'acceptances_removed': sorted(set(state['accepted']) & affected),
              'observations_to_recheck': sorted(key for key in observations.keys() & affected
                                                if not observations[key]['needs_recheck'])}
    return {**review, 'review_sha256': digest(encode(review))}


def apply_recall(state, review):
    state['accepted'] = sorted(set(state['accepted']) - set(review['acceptances_removed']))
    for key in review['acceptances_removed']:
        state['accepted_wave'].pop(key, None)
    flag_rechecks(state, set(review['observations_to_recheck']))


def checked_recall(db, name, revision, receipt, after):
    """Verify both the recorded decision and its applied effect before attributing history."""
    _, before = load(db, name, revision - 1)
    if not isinstance(receipt, dict) or not isinstance(receipt.get('source_scenario'), str):
        raise RecordError('invalid signoff recall receipt')
    review = review_recall(db, name, revision - 1, before, receipt['source_scenario'], receipt['signoff_revision'])
    if review['status'] != 'ready' or encode(review) != encode(receipt):
        raise RecordError('signoff recall receipt differs from the reconstructed impact')
    apply_recall(before, review)
    if encode(before) != encode(after):
        raise RecordError('signoff recall effect differs from the stored snapshot')
    return review['cohort']


def fork_snapshots(db, args, revision):
    """Bind the selected proposal to its unchanged fork point."""
    source_revision, proposal = load(db, args.source, args.source_revision)
    origin = db.execute('SELECT operation, detail FROM revisions WHERE scenario=? AND revision=1',
                        (args.source,)).fetchone()
    if not origin or origin['operation'] != 'fork' or args.source == args.scenario:
        raise RecordError('source must be a direct fork of the destination')
    lineage = json.loads(origin['detail'])
    if lineage['from_scenario'] != args.scenario:
        raise RecordError('source must be a direct fork of the destination')
    if type(lineage['from_revision']) is not int:
        raise RecordError('fork origin has an invalid revision')
    base_revision, base = load(db, args.scenario, lineage['from_revision'])
    _, fork_start = load(db, args.source, 1)
    if encode(base) != encode(fork_start) or revision < base_revision:
        raise RecordError('fork origin does not match the selected destination history')
    return base_revision, base, source_revision, proposal


def fork_inputs(state):
    """Compare independent planning inputs without treating a moved forecast as another edit."""
    values = {('workers', None): state['workers'], ('through_wave', None): state.get('through_wave', 0)}
    for key, item in assignments_by_id(state).items():
        values['effort', key] = state['efforts'].get(key, 1)
        values['role', key] = item['brief']['role']
        values['depends_on', key] = sorted(item['depends_on'])
        values['accepted', key] = key in state['accepted']
    for field, group in (('role_cap', 'role_caps'), ('outages', 'outages'), ('deadline', 'deadlines'),
                         ('observation', 'observations'), ('accepted_wave', 'accepted_wave'),
                         ('exception', 'exceptions')):
        for key, value in state.get(group, {}).items():
            values[field, key] = value
    return values


def review_fork(db, args, revision, destination):
    base_revision, base, source_revision, proposal = fork_snapshots(db, args, revision)
    original, current, proposed = map(fork_inputs, (base, destination, proposal))
    changes = {kind: [] for kind in ('destination_only', 'source_only', 'matching', 'conflicts')}
    for key in sorted(original.keys() | current.keys() | proposed.keys()):
        old, left, right = original.get(key), current.get(key), proposed.get(key)
        if old == left == right:
            continue
        kind = ('matching' if left == right else 'source_only' if left == old else
                'destination_only' if right == old else 'conflicts')
        changes[kind].append({'field': key[0], 'key': key[1], 'base': old,
                              'destination': left, 'source': right})
    return {'scenario': args.scenario, 'revision': revision, 'base_revision': base_revision,
            'source': args.source, 'source_revision': source_revision, 'changes': changes}


def review_date(db, args, revision, destination):
    """Assess one date against the destination while retaining immutable fork provenance."""
    base_revision, base, source_revision, proposal = fork_snapshots(db, args, revision)
    key = args.assignment
    if key not in {item['id'] for item in base['plan']['assignments']}:
        raise RecordError('unknown assignment')
    original = base['deadlines'].get(key)
    proposed = proposal['deadlines'].get(key)
    current = destination['deadlines'].get(key)
    report = {'scenario': args.scenario, 'revision': revision, 'base_revision': base_revision,
              'source': args.source, 'source_revision': source_revision,
              'source_sha256': digest(encode(proposal)), 'assignment': key,
              'original_wave': original, 'current_wave': current, 'proposed_wave': proposed}
    if original is None or proposed is None or original == proposed:
        return {**report, 'status': 'no_revised_date'}
    if current == proposed:
        return {**report, 'status': 'already_matches'}
    if current != original:
        return {**report, 'status': 'date_conflict'}
    if settled_target(proposal, key):
        return {**report, 'status': 'source_target_settled'}
    candidate = {**destination, 'deadlines': {**destination['deadlines'], key: proposed}}
    check = deadline_check(candidate)
    if key in check['historical_deadlines']:
        return {**report, 'status': 'destination_target_settled'}
    status = check['baseline']['status']
    return {**report, 'status': 'ready' if status == 'feasible' else status,
            'deadline_check': check}


def outcome_history(db, name, anchor, evidence):
    """Find the first effective break in each assignment's recorded delivery since the anchor."""
    if anchor > evidence:
        raise RecordError('evidence revision must be at or after the commitment revision')
    rows = db.execute('SELECT revision, operation, detail FROM revisions WHERE scenario=? '
                      'AND revision>? AND revision<=? ORDER BY revision DESC', (name, anchor, evidence))
    expected = evidence
    changes = {}
    amendments = {}
    for row in rows:
        revision = row['revision']
        if revision > expected:
            continue  # A restore discarded these revisions.
        if revision != expected:
            raise RecordError('missing revision in effective outcome history')
        operation = row['operation']
        expected = revision - 1
        if operation not in ('restore', 'depend', 'retract', 'recall-signoff', 'observe', 'amend'):
            continue
        detail = json.loads(row['detail'])
        event = {'revision': revision, 'operation': operation}
        _, after = load(db, name, revision)
        if operation == 'restore':
            target = detail['from_revision']
            if type(target) is not int or not 1 <= target < revision:
                raise RecordError('invalid restore revision in planning history')
            _, restored = load(db, name, target)
            if encode(after) != encode(restored):
                raise RecordError('restore origin does not match the stored snapshot')
            if target < anchor:
                return {}, {**event, 'from_revision': target}
            expected = target
        elif operation == 'recall-signoff':
            for key in checked_recall(db, name, revision, detail, after):
                changes[key] = {**event, 'assignment': key}
        elif operation in ('depend', 'retract'):
            key = detail['assignment']
            changes[key] = {**event, 'assignment': key}
        elif operation == 'amend':
            # Walking backward, only the last correction to each report survives.
            for report_row in detail['assignments']:
                key = report_row['id']
                amendments.setdefault(key, after['observations'][key])
        else:
            _, before = load(db, name, revision - 1)
            for report_row in detail['assignments']:
                key = report_row['id']
                prior = before.get('observations', {}).get(key)
                current = amendments.pop(key, after['observations'][key])
                if (prior and prior['remaining'] == 0 and not prior['needs_recheck']
                        and (current['remaining'] > 0 or current['spent'] > prior['spent'])):
                    changes[key] = {**event, 'assignment': key, 'reason': 'completed_work_reopened'}
    if expected != anchor:
        raise RecordError('missing revision in effective outcome history')
    return changes, None


def report_increments(db, name, revision, evidence, cohort_revision=None, tracked=None, *, legacy_bounds=False):
    """Recover effective historical checkpoints, including work inherited by forks."""
    increments = []
    amended = {}
    latest_finish = {}
    balances = {key: row['spent'] for key, row in evidence.get('observations', {}).items()}
    visited = {name}
    cohort_hash = hashlib.sha256() if tracked is not None else None
    zero_rows = []
    requested = (name, cohort_revision)
    included = cohort_revision is None
    while revision:
        rows = db.execute('SELECT revision, operation, detail FROM revisions WHERE scenario=? '
                          'AND revision<=? ORDER BY revision DESC', (name, revision))
        for row in rows:
            if row['revision'] != revision:
                raise RecordError('missing revision in effort history')
            if (name, revision) == requested:
                included = True
            operation = row['operation']
            if operation in ('restore', 'fork'):
                detail = json.loads(row['detail'])
                target = detail['from_revision']
                parent = name if operation == 'restore' else scenario_name(detail['from_scenario'])
                if (type(target) is not int or target < 1 or
                        (operation == 'restore' and target >= revision) or
                        (operation == 'fork' and (revision != 1 or parent in visited))):
                    raise RecordError('invalid origin in effort history')
                _, snapshot = load(db, name, revision)
                _, origin = load(db, parent, target)
                if encode(snapshot) != encode(origin):
                    raise RecordError('effort history origin differs from stored snapshot')
                visited.add(parent)
                name, revision = parent, target
                break
            if operation in ('amend', 'observe'):
                _, state = load(db, name, revision)
                _, before = load(db, name, revision - 1)
                previous = before.get('observations', {})
                observed = state['observations']
                detail = json.loads(row['detail'])
                declared = {item['id'] for item in detail['assignments']}
                changed = {key for key in observed if observed[key] != previous.get(key)}
                if len(declared) != len(detail['assignments']) or not changed <= declared:
                    raise RecordError('checkpoint entries disagree with stored observations')
                if cohort_hash is not None and included and operation == 'observe' and declared:
                    cohort_hash.update((encode([name, revision, sorted(declared)]) + '\n').encode('ascii'))
                items = {item['id']: item for item in state['plan']['assignments']}
                for item in detail['assignments']:
                    key = item['id']
                    obs = observed[key]
                    if (obs['through_wave'] != detail['through_wave'] or obs['spent'] != item['spent']
                            or obs['remaining'] != item['remaining'] or
                            ('completed_wave' in item and obs['completed_wave'] != item['completed_wave'])):
                        raise RecordError('checkpoint entry differs from stored observation')
                    pin = {'scenario': name, 'revision': revision}
                    if operation == 'amend':
                        amended.setdefault(key, (obs, pin))
                        continue
                    obs, effective_pin = amended.pop(key, (obs, pin))
                    last = obs['through_wave']
                    completion = None
                    if obs['remaining'] == 0:
                        last = obs['completed_wave'] or obs['completed_by_wave']
                        completion = (obs['spent'], obs['earliest_completion'], obs['completed_by_wave'])
                    upper_pin = effective_pin
                    if key in latest_finish:
                        bound, source, later_completion = latest_finish[key]
                        # Consecutive reports can describe the same completion.
                        # The corrected date can move in either direction within
                        # its original window. Never extend a different checkpoint.
                        same = completion is not None and completion == later_completion
                        if bound < last or (same and not legacy_bounds and bound > last):
                            last, upper_pin = bound, source
                    latest_finish[key] = last, upper_pin, completion
                    if balances.get(key, 0) != obs['spent']:
                        raise RecordError('effective checkpoint balances do not reconcile')
                    balances[key] = obs['previous_spent']
                    effort = obs['spent'] - obs['previous_spent']
                    if effort and included:
                        parents = items[key]['depends_on']
                        accepted = state.get('accepted_wave', {})
                        first = 1 + max([obs['previous_wave']] + [accepted.get(k, 0) for k in parents])
                        increments.append({'assignment': key, 'role': items[key]['brief']['role'],
                                           'source_scenario': name, 'report_revision': revision,
                                           'effective_report': effective_pin, 'upper_bound_source': upper_pin,
                                           'first': first, 'last': last, 'effort': effort})
                        if len(increments) > MAX_INCREMENTS:
                            return None, {}
                    elif included and tracked is not None and (name, revision, key) in tracked:
                        zero_rows.append({'source_scenario': name, 'report_revision': revision,
                                          'assignment': key, 'effort': 0, 'effective_report': effective_pin})
            revision -= 1
        else:
            if revision:
                raise RecordError('missing revision in effort history')
    if not included:
        raise RecordError('opening evidence revision is absent from effective scenario history')
    if amended or any(balances.values()):
        raise RecordError('effective checkpoints do not reach their opening balances')
    trace = {} if cohort_hash is None else {'cohort_sha256': cohort_hash.hexdigest(),
                                            'zeroed_checkpoints': list(reversed(zero_rows))}
    return list(reversed(increments)), trace


def effort_study(db, name, evidence_revision, calendar_revision, cohort_revision=None, tracked=None,
                 *, legacy_bounds=False):
    revision, evidence = load(db, name, evidence_revision)
    _, calendar = load(db, name, calendar_revision)
    increments, trace = report_increments(db, name, revision, evidence, cohort_revision, tracked,
                                          legacy_bounds=legacy_bounds)
    study = {'status': 'scope_limit'} if increments is None else reconcile(calendar, increments)
    return {'scenario': name, 'revision': revision, 'calendar_revision': calendar_revision,
            'workers': int(calendar['workers']), 'role_caps': calendar['role_caps'],
            'outages': calendar['outages'], 'increment_limit': MAX_INCREMENTS, **study, **trace}


def compare_forecasts(left, right):
    # Include deadline uncertainty in the CLI without changing saved transfer receipt digests.
    key = 'unverified_completion_deadlines'
    return {**compare(left, right), key: {'before': left[key], 'after': right[key]}}


def apply_change(state, args):
    """Keep the same acceptance timestamps in forecasts and recorded decisions."""
    accepted = set(state['accepted'])
    change(state, args)
    removed = accepted - set(state['accepted'])
    for key in removed:
        state.get('accepted_wave', {}).pop(key, None)
    return sorted(removed)


def restore_target(db, name, revision, state, target):
    _, saved = load(db, name, target)
    if target > revision:
        raise RecordError('restore target must precede the reviewed revision')
    if saved == state:
        raise RecordError('operation leaves the scenario unchanged')
    review = digest(encode([name, revision, target, digest(encode(state)), digest(encode(saved))]))
    return saved, review


def preview_restore(db, name, revision, state, target):
    saved, review = restore_target(db, name, revision, state, target)
    previous, restored = state.get('observations', {}), saved.get('observations', {})
    old_holds = {key for key, row in state['exceptions'].items() if row['status'] == 'open'}
    new_holds = {key for key, row in saved['exceptions'].items() if row['status'] == 'open'}
    return {'scenario': name, 'revision': revision, 'from_revision': target, 'review_sha256': review,
            'acceptance_removed': sorted(set(state['accepted']) - set(saved['accepted'])),
            'acceptance_restored': sorted(set(saved['accepted']) - set(state['accepted'])),
            'observations_changed': sorted(key for key in previous.keys() | restored.keys()
                                           if previous.get(key) != restored.get(key)),
            'reopened_exceptions': sorted(new_holds - old_holds),
            'holds_removed': sorted(old_holds - new_holds),
            'impact': compare_forecasts(forecast(state), forecast(saved))}


def staffing_changes(args):
    if len(args.workers) > 1 or len({role for role, _ in args.staff}) != len(args.staff):
        raise RecordError('specify the worker count and each role at most once')
    if args.workers:
        yield 'workers', {'count': args.workers[0]}
    for role, count in args.staff:
        try:
            slots = int(count)
        except ValueError:
            raise RecordError('role capacity must be an integer') from None
        yield 'staff', {'role': role, 'count': slots}
    # Remove old windows first so a replacement can overlap its predecessor.
    for operation, windows in (('remove-outage', args.remove_outage), ('outage', args.outage)):
        for role, first, last in windows:
            try:
                start, end = int(first), int(last)
            except ValueError:
                raise RecordError('outage waves must be integers') from None
            yield operation, {'role': role, 'first': start, 'last': end}


def estimates(db, args, name, revision, state):
    """Review the combined schedule, then record ordinary effort events atomically."""
    original = encode(state)
    candidate = json.loads(original)
    selected = {}
    for key, amount in args.estimates:
        if key in selected:
            raise RecordError('specify each assignment once')
        if key in state['accepted'] or key in state.get('observations', {}):
            raise RecordError('estimate only unobserved, unaccepted work')
        try:
            waves = int(amount)
        except ValueError:
            raise RecordError('effort must be an integer') from None
        change(candidate, argparse.Namespace(command='effort', assignment=key, waves=waves))
        previous = state['efforts'].get(key, 1)
        if previous == waves:
            raise RecordError('each estimate must change the planned effort')
        selected[key] = {'previous': previous, 'waves': waves}
    review = digest(encode(['estimates', name, revision, digest(original), selected]))
    detail = {'review_sha256': review, 'estimates': selected}
    if args.command == 'preview-estimates':
        before, after = forecast(state), forecast(candidate)
        return {'scenario': name, 'revision': revision, **detail,
                'before_finish': before['scheduled_finish'], 'after_finish': after['scheduled_finish'],
                'before_complete': before['complete_forecast'], 'after_complete': after['complete_forecast'],
                'impact': compare_forecasts(before, after)}
    if args.expect != revision or args.review_sha256 != review:
        raise RecordError('review the current scenario and exact estimates again')
    for current, key in enumerate(sorted(selected), revision + 1):
        waves = selected[key]['waves']
        state['efforts'][key] = waves
        receipt = append(db, name, current, args, state,
                         {'assignment': key, 'waves': waves, 'acceptance_removed': [],
                          'review_sha256': review}, operation='effort')
    return {**receipt, **detail, 'from_revision': revision}


def forecast_problems(report, finish_by, relaxed=()):
    problems = []
    if not report['complete_forecast']:
        problems.append('incomplete')
    if report['scheduled_finish'] > finish_by:
        problems.append('past_target')
    if relaxed:
        problems.append('relaxed_deadlines')
    for key in ('late', 'unforecastable_deadlines', 'unverified_completion_deadlines'):
        if report[key]:
            problems.append(key)
    return problems


def forecast_trial(candidate, value, target):
    report = forecast(candidate)
    return {'value': value, 'finish': report['scheduled_finish'], 'late': report['late'],
            'problems': forecast_problems(report, target)}


def search_calendar(args, revision, state):
    """Enumerate bounded alternatives at one pinned revision, without creating forks."""
    if not 1 <= args.finish_by <= 2**53 - 1:
        raise RecordError('finish target must be a positive calendar wave')
    trials = []
    result = {'scenario': args.scenario, 'revision': revision, 'finish_by': args.finish_by, 'trials': trials}
    if args.command == 'effort-room':
        key = args.assignment
        if key not in assignments_by_id(state):
            raise RecordError('unknown assignment')
        if key in state['accepted'] or key in state.get('observations', {}):
            raise RecordError('estimate only unobserved, unaccepted work')
        current = state['efforts'].get(key, 1)
        for waves in range(current, 65):
            candidate = {**state, 'efforts': {**state['efforts'], key: waves}}
            trials.append(forecast_trial(candidate, waves, args.finish_by))
        qualified = [trial['value'] for trial in trials if not trial['problems']]
        maximum = max(qualified, default=None)
        return {**result, 'assignment': key, 'current_effort': current, 'qualified': qualified,
                'maximum_effort': maximum, 'extra_waves': maximum - current if maximum is not None else None}
    if not state.get('through_wave', 0) < args.first <= args.last < args.first + 64:
        raise RecordError('select one to 64 future starting waves')
    if not 1 <= args.duration <= 4096 or args.last + args.duration - 1 > 2**53 - 1:
        raise RecordError('outage duration or end is outside calendar limits')
    for first in range(args.first, args.last + 1):
        last = first + args.duration - 1
        if any(a <= last and first <= b for a, b in state['outages'].get(args.role, [])):
            trials.append({'value': first, 'end': last, 'finish': None, 'late': [], 'problems': ['overlap']})
            continue
        candidate = {**state, 'outages': {role: list(windows) for role, windows in state['outages'].items()}}
        change(candidate, argparse.Namespace(command='outage', role=args.role, first=first, last=last))
        trials.append({**forecast_trial(candidate, first, args.finish_by), 'end': last})
    return {**result, 'role': args.role, 'duration': args.duration,
            'qualified': [trial['value'] for trial in trials if not trial['problems']]}


def shortlist(db, args, revision, state):
    """Screen pinned alternatives under the recorded scheduler in a single read."""
    if not 1 <= args.finish_by <= 2**53 - 1:
        raise RecordError('finish target must be a positive calendar wave')
    if len(args.candidate) > 64:
        raise RecordError('select up to 64 alternatives')
    rows, qualified, seen = [], [], set()
    for name, value in args.candidate:
        try:
            pin = int(value)
        except ValueError:
            raise RecordError('candidate revision must be an integer') from None
        if (name, pin) in seen:
            raise RecordError('select each scenario revision only once')
        seen.add((name, pin))
        _, candidate = load(db, name, pin)
        if candidate['source_sha256'] != state['source_sha256']:
            raise RecordError('all scenarios must share the same source plan')
        report = forecast(candidate)
        relaxed = sorted(key for key, due in state['deadlines'].items()
                         if key not in candidate['deadlines'] or candidate['deadlines'][key] > due)
        problems = forecast_problems(report, args.finish_by, relaxed)
        identity = {'scenario': name, 'revision': pin}
        rows.append({**identity, 'scheduled_finish': report['scheduled_finish'],
                     'complete_forecast': report['complete_forecast'], 'problems': problems,
                     'relaxed_deadlines': relaxed, 'late': report['late'],
                     'unverified_completion_deadlines': report['unverified_completion_deadlines'],
                     'unforecastable_deadlines': report['unforecastable_deadlines']})
        if not problems:
            qualified.append(identity)
    return {'scenario': args.scenario, 'revision': revision, 'finish_by': args.finish_by,
            'candidates': rows, 'qualified': qualified}


def capacity_calendar(args, revision, state):
    """Intersect existing work and outage intervals with a future window."""
    first, last = args.first, args.last
    workers = state['workers']
    if not state.get('through_wave', 0) < first <= last <= 2**53 - 1:
        raise RecordError('select an inclusive range of future waves')
    total = workers * (last - first + 1)
    if total > 2**53 - 1:
        raise RecordError('choose a smaller range for exact worker-wave totals')
    prediction = forecast(state)
    roles = sorted(planning_roles(state))
    assignments = prediction['assignments']
    edges = {first, last + 1}
    for windows in [row['segments'] for row in assignments.values()] + list(state['outages'].values()):
        for start, end in windows:
            if start <= last and end >= first:
                edges.update((max(first, start), min(last, end) + 1))
    intervals, scheduled = [], 0
    boundaries = sorted(edges)
    for start, stop in zip(boundaries, boundaries[1:]):
        active = [key for key, row in assignments.items()
                  if any(a <= start <= b for a, b in row['segments'])]
        unavailable = [role for role in roles if any(a <= start <= b for a, b in state['outages'].get(role, []))]
        free = workers - len(active)
        available = {}
        for role in roles:
            used = sum(assignments[key]['role'] == role for key in active)
            cap = state['role_caps'].get(role, workers)
            available[role] = 0 if role in unavailable else min(free, cap - used)
        scheduled += len(active) * (stop - start)
        intervals.append({'first': start, 'last': stop - 1, 'active': sorted(active),
                          'outages': unavailable, 'workers_free': free, 'role_free': available})
    result = {'scenario': args.scenario, 'revision': revision, 'first': first, 'last': last,
              'complete_forecast': prediction['complete_forecast']}
    if args.command == 'capacity-calendar':
        return {**result, 'intervals': intervals, 'workers': workers, 'scheduled_worker_waves': scheduled,
                'free_worker_waves': total - scheduled}
    return {**result, **fit_work(args, roles, intervals, prediction['complete_forecast'])}


def fit_work(args, roles, intervals, complete):
    """Return inclusive start ranges for fixed simultaneous roles without shifting work."""
    if not 1 <= args.duration <= 2**53 - 1:
        raise RecordError('duration must be a positive number of waves within calendar limits')
    demand = {}
    for role, count in args.need:
        if role not in roles or role in demand or not re.fullmatch(r'[1-9][0-9]?', count) or int(count) > 64:
            raise RecordError('request each known role once with a count from 1 to 64')
        demand[role] = int(count)
    result = {'duration': args.duration, 'need': demand}
    if args.max_gap is not None:
        if not args.split or not 0 <= args.max_gap <= 2**53 - 1:
            raise RecordError('a nonnegative maximum gap requires split work')
        result['max_gap'] = args.max_gap
    if not complete:
        return {**result, 'status': 'incomplete_forecast', 'segments' if args.split else 'start_ranges': None}
    runs = []
    for row in intervals:
        if (sum(demand.values()) > row['workers_free'] or
                any(count > row['role_free'][role] for role, count in demand.items())):
            continue
        if runs and runs[-1][1] + 1 == row['first']:
            runs[-1][1] = row['last']
        else:
            runs.append([row['first'], row['last']])
    if args.split:
        remaining = best_shortfall = args.duration
        segments = []
        for first, last in runs:
            # An excessive pause discards the entire earlier chain. Within a
            # chain, taking each available wave gives the earliest finish.
            if segments and args.max_gap is not None and first - segments[-1][1] - 1 > args.max_gap:
                best_shortfall = min(best_shortfall, remaining)
                remaining = args.duration
                segments = []
            length = min(remaining, last - first + 1)
            segments.append([first, first + length - 1])
            remaining -= length
            if not remaining:
                break
        return {**result, 'status': 'no_fit' if remaining else 'fits',
                'segments': None if remaining else segments, 'shortfall': min(best_shortfall, remaining)}
    starts = [[a, b - args.duration + 1] for a, b in runs if b - a + 1 >= args.duration]
    return {**result, 'status': 'fits' if starts else 'no_fit', 'start_ranges': starts}


def transfer_options(state, assignment):
    current = forecast(state)
    if assignment not in current['assignments']:
        raise RecordError('unknown assignment')
    row = current['assignments'][assignment]
    options = []
    for role in sorted(planning_roles(state)):
        if role == row['role']:
            continue
        review, candidate = review_transfer(state, assignment, role)
        option = {'incoming_role': role, 'status': review['status'], 'finish': None}
        if candidate is not None:
            change_set = review['forecast_change']
            after = change_set['assignments_changed'][assignment]['after']
            option.update(finish=after['finish'], late_by=after['late_by'],
                          complete_forecast=change_set['complete_after'],
                          scheduled_finish=current['scheduled_finish'] + change_set['scheduled_finish_delta'],
                          newly_late=change_set['newly_late'], no_longer_late=change_set['no_longer_late'])
        options.append(option)
    return {'assignment': assignment, 'outgoing_role': row['role'], 'current_finish': row['finish'],
            'deadline': row['deadline'], 'options': options}


def resolution_impact(before, after, keys):
    affected = set().union(*(before['exception_impact'][key] for key in keys))
    remaining = {key: sorted(overlap) for key, tasks in after['exception_impact'].items()
                 if (overlap := affected.intersection(tasks))}
    scheduled = sorted(key for key in affected if after['assignments'][key]['status'] == 'scheduled')
    return {'remaining_holds': remaining, 'newly_scheduled': scheduled}


def owner_impact(state, together=None):
    before = forecast(state)
    groups, tasks = {}, {}
    for key, affected in before['exception_impact'].items():
        owner = state['exceptions'][key]['owner']
        groups.setdefault(owner, set()).add(key)
        for task in affected:
            tasks.setdefault(task, set()).add(owner)
    if together is not None:
        if len(together) < 2 or len(set(together)) != len(together) or not set(together) <= groups.keys():
            raise RecordError('select two or more distinct owners with open exceptions')
        keys = set().union(*(groups[owner] for owner in together))
        remaining = {k: v for k, v in state['exceptions'].items() if k not in keys}
        after = forecast({**state, 'exceptions': remaining})
        return {'together': sorted(together), 'selected': sorted(keys), **resolution_impact(before, after, keys)}
    owners = []
    for owner, keys in sorted(groups.items()):
        remaining = {k: v for k, v in state['exceptions'].items() if k not in keys}
        after = forecast({**state, 'exceptions': remaining})
        owners.append({'owner': owner, 'selected': sorted(keys), **resolution_impact(before, after, keys)})
    return {'owners': owners, 'joint_tasks': {k: sorted(v) for k, v in tasks.items() if len(v) > 1}}


def run(args):
    scenario_name(args.scenario)
    if args.command == 'init':
        return initialize(args)
    if args.command == 'backup':
        return backup_workspace(args.database, args.output)
    case_write = args.command == 'effort-case' and args.case_action in ('open', 'close', 'withdraw')
    writes_revision = args.command in (*MUTATIONS, 'fork', 'adopt-date', 'transfer-role', 'accept-batch', 'recall-signoff')
    with transaction(args.database, case_write or writes_revision) as db:
        if args.command == 'handoff':
            return handoff(db, args)
        if args.command == 'list':
            rows = db.execute('SELECT scenario, MAX(revision) AS revision FROM revisions '
                              'GROUP BY scenario ORDER BY scenario')
            return {'scenarios': [dict(row) for row in rows]}
        name = args.scenario
        if args.command == 'effort-reconciliation':
            return effort_study(db, name, args.revision, args.calendar_revision)
        revision, state = load(db, name, getattr(args, 'revision', None))
        if args.command in ('capacity-calendar', 'fit-work'):
            return capacity_calendar(args, revision, state)
        if args.command == 'acceptance-queue':
            return {'scenario': name, 'revision': revision, **acceptance_queue(state)}
        if args.command == 'signoff-for':
            return {'scenario': name, 'revision': revision, **signoff_for(state, name, revision, args.assignment)}
        if args.command == 'target-timing':
            return {'scenario': name, 'revision': revision, **target_timing(state, args.assignment, args.finish_by)}
        if args.command == 'transfer-options':
            return {'scenario': name, 'revision': revision, **transfer_options(state, args.assignment)}
        if args.command == 'owner-impact':
            return {'scenario': name, 'revision': revision, **owner_impact(state, args.together)}
        if args.command in ('preview-estimates', 'apply-estimates'):
            return estimates(db, args, name, revision, state)
        if args.command in ('effort-room', 'outage-starts'):
            return search_calendar(args, revision, state)
        if args.command == 'shortlist':
            return shortlist(db, args, revision, state)
        if args.command in ('review-recall', 'recall-signoff'):
            if args.command == 'recall-signoff' and args.expect != revision:
                raise RecordError('stale revision; review the current recall impact')
            review = review_recall(db, name, revision, state, args.source_scenario or name, args.signoff_revision)
            if args.command == 'review-recall':
                return review
            if review['status'] != 'ready':
                raise RecordError('signoff recall refused: ' + review['status'])
            if review['review_sha256'] != args.review_sha256:
                raise RecordError('recall review digest does not match the current impact')
            apply_recall(state, review)
            effort_cases.ensure_schema(db)
            db.execute(f'PRAGMA user_version={RECALL_FORMAT}')
            return append(db, name, revision + 1, args, state, review)
        if args.command in ('review-acceptance', 'accept-batch'):
            if args.command == 'accept-batch' and args.expect != revision:
                raise RecordError('stale revision; review the current signoff cohort')
            review = review_acceptance(state, name, revision, args.assignments)
            if args.command == 'review-acceptance':
                return review
            if review['status'] != 'ready':
                raise RecordError('collective signoff blocked; inspect the pinned acceptance review')
            if review['review_sha256'] != args.review_sha256:
                raise RecordError('acceptance review digest does not match this scenario, revision and cohort')
            detail = apply_signoff(state, review)
            return append(db, name, revision + 1, args, state, detail, operation='accept')
        if args.command in ('review-transfer', 'transfer-role'):
            if args.command == 'transfer-role' and args.expect != revision:
                raise RecordError('stale revision; review the latest scenario before transferring work')
            review, candidate = review_transfer(state, args.assignment, args.to)
            review.update(scenario=name, reviewed_revision=revision)
            if candidate is not None:
                review['observation_sha256'] = digest(encode(state['observations'][args.assignment]))
            if args.command == 'review-transfer':
                return review
            if candidate is None:
                raise RecordError('role transfer refused: ' + review['status'])
            effect = review.pop('forecast_change')
            review['forecast_change_sha256'] = digest(encode(effect))
            effort_cases.ensure_schema(db)
            if db.execute('PRAGMA user_version').fetchone()[0] < ROLE_TRANSFER_FORMAT:
                db.execute(f'PRAGMA user_version={ROLE_TRANSFER_FORMAT}')
            return append(db, name, revision + 1, args, candidate, review)
        if args.command == 'effort-case':
            def study(evidence_revision, calendar_revision, cohort_revision, tracked=frozenset(), *, legacy_bounds=False):
                return effort_study(db, name, evidence_revision, calendar_revision, cohort_revision, tracked,
                                    legacy_bounds=legacy_bounds)
            return effort_cases.run(db, args, revision, study)
        if args.command == 'commitment-outcomes':
            anchor, committed = load(db, name, args.commitment_revision)

            def grade(at, snapshot):
                changes, reset = outcome_history(db, name, anchor, at)
                return commitment_outcomes(name, anchor, committed, at, snapshot, changes, reset)

            result = grade(revision, state)
            if args.since_revision is not None:
                if not anchor <= args.since_revision <= revision:
                    raise RecordError('comparison must be between the commitment and evidence revisions')
                earlier = grade(*load(db, name, args.since_revision))
                result['comparison'] = compare_outcomes(earlier, result)
            if args.require_met:
                tasks = set(args.require_met)
                if len(tasks) != len(args.require_met) or not tasks <= result['assignments'].keys():
                    raise RecordError('require distinct outstanding assignments from the commitment revision')
                result['required_commitments'] = sorted(tasks)
                result['unmet_commitments'] = [
                    key for key in sorted(tasks) if result['assignments'][key]['verdict'] != 'met'
                ]
            return result
        if args.command == 'review-fork':
            return review_fork(db, args, revision, state)
        if args.command in ('review-date', 'adopt-date'):
            if args.command == 'adopt-date' and args.expect != revision:
                raise RecordError('stale revision; review the current destination and retry')
            report = review_date(db, args, revision, state)
            if args.command == 'review-date':
                return report
            if report['status'] != 'ready':
                raise RecordError('date adoption refused: ' + report['status'])
            detail = {key: value for key, value in report.items() if key != 'deadline_check'}
            detail.update(decision='adopt-date', wave=report['proposed_wave'],
                          witness_sha256=digest(encode(report['deadline_check']['baseline']['witness'])))
            state['deadlines'][args.assignment] = report['proposed_wave']
            return append(db, name, revision + 1, args, state, detail, operation='deadline')
        if args.command == 'deadline-relief':
            return {'scenario': name, 'revision': revision, **deadline_relief(state, args.protect)}
        if args.command == 'deadline-shift':
            return {'scenario': name, 'revision': revision, **deadline_shift(state, args.protect, args.max_waves)}
        if args.command == 'deadline-extension':
            return {'scenario': name, 'revision': revision, **deadline_extension(state, args.assignment, args.latest)}
        if args.command == 'deadline-staffing':
            return {'scenario': name, 'revision': revision, **deadline_staffing(state)}
        if args.command == 'deadline-check':
            return {'scenario': name, 'revision': revision, **deadline_check(state, args.role_slot)}
        if args.command in ('preview-effort', 'preview-observation', 'preview-amend',
                            'preview-depend', 'preview-retract', 'preview-resolve', 'apply-resolve',
                            'preview-staffing', 'apply-staffing'):
            before = forecast(state)
            original = encode(state)
            if args.command in ('preview-observation', 'preview-amend'):
                record, source_digest = load_json_snapshot(args.record)
                detail = observe(state, record, amend=args.command == 'preview-amend')
                detail['source_sha256'] = source_digest
            elif args.command in ('preview-staffing', 'apply-staffing'):
                # Keep the original forecast's calendar intact while changing the copy.
                state = json.loads(original)
                proposal = list(staffing_changes(args))
                review = digest(encode([name, revision, digest(original), proposal]))
                apply = args.command == 'apply-staffing'
                if apply and (args.expect != revision or args.review_sha256 != review):
                    raise RecordError('staffing review does not match this scenario, revision and proposal')
                current = revision
                for operation, settings in proposal:
                    unchanged = ((operation == 'workers' and state['workers'] == settings['count']) or
                                 (operation == 'staff' and state['role_caps'].get(settings['role']) == settings['count']))
                    change(state, argparse.Namespace(command=operation, **settings))
                    if apply and not unchanged:
                        # A later invalid window or a net no-op rolls back the entire transaction.
                        current += 1
                        receipt = append(db, name, current, args, state,
                                         {**settings, 'acceptance_removed': [], 'review_sha256': review},
                                         operation=operation)
                detail = {'workers': state['workers'], 'role_caps': state['role_caps'], 'review_sha256': review}
                if args.remove_outage or args.outage:
                    detail['outages'] = state['outages']
            elif args.command in ('preview-resolve', 'apply-resolve'):
                targets = getattr(args, 'for_task', None)
                if targets:
                    if args.keys or len(targets) != len(set(targets)):
                        raise RecordError('select distinct tasks or explicit exception keys, not both')
                    blocking = {}
                    for target in targets:
                        if target not in before['assignments']:
                            raise RecordError('unknown assignment')
                        blocking[target] = sorted(key for key, affected in before['exception_impact'].items()
                                                  if target in affected)
                        if not blocking[target]:
                            raise RecordError('each selected task must have an open blocking exception')
                    keys = sorted(set().union(*blocking.values()))
                else:
                    keys = sorted(args.keys)
                if not keys:
                    raise RecordError('select at least one exception key or held task')
                if len(set(keys)) != len(keys):
                    raise RecordError('select each exception only once')
                if any(key not in before['exception_impact'] for key in keys):
                    raise RecordError('exception is unknown or already resolved')
                review = digest(encode(['resolve', name, revision, digest(original), keys]))
                detail = {'selected': keys, 'review_sha256': review}
                if targets:
                    detail.update(blocking=blocking, owners={key: state['exceptions'][key]['owner'] for key in keys})
                if args.command == 'apply-resolve':
                    if args.expect != revision or args.review_sha256 != review:
                        raise RecordError('resolution review does not match this scenario, revision and selection')
                    # One transaction, with ordinary resolve events for history and portable replay.
                    for current, key in enumerate(keys, revision + 1):
                        change(state, argparse.Namespace(command='resolve', key=key,
                                                        actor=args.actor, reason=args.reason))
                        receipt = append(db, name, current, args, state,
                                         {'key': key, 'acceptance_removed': [], 'review_sha256': review},
                                         operation='resolve')
                    return {**receipt, **detail, 'from_revision': revision}
                # Omit the selected holds in memory. Do not invent a resolution or an actor.
                state = json.loads(original)
                for key in keys:
                    del state['exceptions'][key]
            elif args.command in ('preview-depend', 'preview-retract'):
                # Observations are changed in place when dependencies are invalidated.
                state = json.loads(original)
                operation = args.command.removeprefix('preview-')
                proposed = argparse.Namespace(**{**vars(args), 'command': operation})
                detail = {'assignment': args.assignment, 'operation': operation,
                          'acceptance_removed': apply_change(state, proposed)}
                if operation == 'depend':
                    detail['on'] = sorted(args.on)
            else:
                detail = {'assignment': args.assignment, 'previous_estimate': state['efforts'].get(args.assignment, 1),
                          'proposed_estimate': args.waves}
                change(state, argparse.Namespace(command='effort', assignment=args.assignment, waves=args.waves))
            if encode(state) == original:
                raise RecordError('operation leaves the scenario unchanged')
            after = forecast(state)
            if args.command == 'apply-staffing':
                return {**receipt, 'from_revision': revision, 'review_sha256': review}
            if args.command == 'preview-resolve':
                detail.update(resolution_impact(before, after, keys))
                if targets:
                    detail['status_after'] = {key: after['assignments'][key]['status'] for key in targets}
            if args.command in ('preview-depend', 'preview-retract'):
                detail['new_rechecks'] = sorted(set(after['unestimated_assignments']) -
                                                 set(before['unestimated_assignments']))
            return {'scenario': name, 'revision': revision, **detail,
                    'before_finish': before['scheduled_finish'], 'after_finish': after['scheduled_finish'],
                    'before_complete': before['complete_forecast'], 'after_complete': after['complete_forecast'],
                    'impact': compare_forecasts(before, after)}
        if args.command == 'preview-restore':
            return preview_restore(db, name, revision, state, args.from_revision)
        if args.command == 'handoff-map':
            return {'scenario': name, 'revision': revision, **review_handoff.alias_map(state)}
        if args.command == 'review-rechecks':
            return {'scenario': name, 'revision': revision, **review_rechecks(state)}
        if args.command == 'show':
            return {'scenario': name, 'revision': revision, 'source_sha256': state['source_sha256'],
                    'plan': state['plan'], 'forecast': forecast(state)}
        if args.command == 'history':
            if not 1 <= args.limit <= 250:
                raise RecordError('history limit must be between 1 and 250')
            rows = db.execute('SELECT revision, actor, reason, operation, detail, recorded, digest '
                              'FROM revisions WHERE scenario=? AND revision<=? '
                              'ORDER BY revision DESC LIMIT ?', (name, revision, args.limit))
            return {'scenario': name, 'events': [{**dict(row), 'detail': json.loads(row['detail'])}
                                                 for row in rows]}
        if args.command == 'fork':
            target = scenario_name(args.target)
            if db.execute('SELECT 1 FROM revisions WHERE scenario=? LIMIT 1', (target,)).fetchone():
                raise RecordError('target scenario already exists')
            return append(db, target, 1, args, state, {'from_scenario': name, 'from_revision': revision})
        if args.command == 'compare':
            other_revision, other = load(db, args.other, args.other_revision)
            return {'before': [name, revision], 'after': [args.other, other_revision],
                    **compare_forecasts(forecast(state), forecast(other))}
        if args.expect != revision:
            raise RecordError('stale revision; inspect the latest scenario and retry')
        detail = {key: value for key, value in vars(args).items() if key not in
                  {'database', 'scenario', 'command', 'expect', 'actor', 'reason', 'record', 'expect_source_sha256'}}
        original_accepted = set(state['accepted'])
        before = encode(state)
        if args.command == 'restore':
            state, review = restore_target(db, name, revision, state, args.from_revision)
            if args.review_sha256 is not None and args.review_sha256 != review:
                raise RecordError('restore review does not match this scenario, revision and target')
            detail.pop('review_sha256')
        elif args.command in ('observe', 'amend'):
            record, source_digest = load_json_snapshot(args.record)
            if args.expect_source_sha256 is not None and source_digest != args.expect_source_sha256:
                raise RecordError('observation source changed; preview the report again before recording it')
            detail.update(observe(state, record, amend=args.command == 'amend'))
            detail['source_sha256'] = source_digest
            # A 2.0 reader must reject this workspace rather than ignore recorded work.
            if db.execute('PRAGMA user_version').fetchone()[0] == LEGACY_FORMAT:
                db.execute(f'PRAGMA user_version={OBSERVATION_FORMAT}')
        else:
            apply_change(state, args)
        if encode(state) == before:
            raise RecordError('operation leaves the scenario unchanged')
        detail['acceptance_removed'] = sorted(original_accepted - set(state['accepted']))
        return append(db, name, revision + 1, args, state, detail)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    add_version_flag(result)
    result.add_argument('database', type=Path, help='local planning database in an existing directory')
    result.add_argument('--scenario', default='baseline', help='scenario name (default: baseline)')
    commands = result.add_subparsers(dest='command', required=True)
    names = {
        'review-recall': 'inspect selective recall of a pinned collective signoff',
        'recall-signoff': 'withdraw an effective collective signoff and its dependent approvals',
        'acceptance-queue': 'discover completed outputs and individual approval effects',
        'signoff-for': 'derive a review from a downstream assignment',
        'review-acceptance': 'review a cohort of observed outputs and their dependency gates',
        'accept-batch': 'sign off every reviewed output in a single decision',
        'capacity-calendar': 'inspect scheduled and unused worker slots by role and future interval',
        'fit-work': 'find uninterrupted openings for simultaneous role needs without displacing work',
        'target-timing': 'work backwards from a finish wave and compare with scheduled delivery',
        'transfer-options': 'compare all incoming roles for one unfinished assignment',
        'owner-impact': 'preview lifting each owner group separately and identify shared blockers',
        'review-transfer': 'review moving an unfinished assignment to another roster role',
        'transfer-role': 'move remaining work after its latest observed checkpoint',
        'effort-case': 'open, review and resolve a collective effort discrepancy',
        'effort-reconciliation': 'check recorded work against one pinned staffing calendar',
        'commitment-outcomes': 'compare pinned outstanding commitments with subsequent recorded work',
        'review-fork': 'separate conflicting, matching and one-sided edits since a direct fork',
        'review-date': 'check a pinned fork date against the destination scenario',
        'adopt-date': 'record one checked date from a direct fork on the guarded destination',
        'deadline-extension': 'find the least justified postponement of one deadline while protecting its peers',
        'deadline-relief': 'find smallest sets of outstanding deadlines to renegotiate',
        'deadline-shift': 'find the least common shift for unprotected deadlines',
        'deadline-staffing': 'find the fewest allowed workers with a verified schedule for outstanding deadlines',
        'deadline-check': 'test deadline feasibility and a one-role-slot staffing counterfactual',
        'handoff-map': 'look up task and role aliases privately in the local workspace',
        'handoff': 'export portable forecast evidence for a pinned range of scenario revisions',
        'init': 'import a validated routing plan into a new workspace',
        'backup': 'save all scenarios, history and effort cases in a new standalone workspace',
        'review-rechecks': 'find stale observations ready for a new report and the holds or approvals still needed',
        'list': 'list scenarios and current revisions', 'show': 'forecast a saved revision',
        'history': 'inspect operator decisions, most recent first',
        'effort-room': 'find higher estimates that still meet the finish target and deadlines',
        'outage-starts': 'find role outage windows that preserve the finish target and deadlines',
        'shortlist': 'find complete plans meeting a target without relaxing the reference deadlines',
        'preview-estimates': 'forecast a set of revised effort estimates together',
        'apply-estimates': 'record all reviewed effort estimates atomically',
        'apply-staffing': 'record a reviewed staffing proposal in one transaction',
        'preview-staffing': 'forecast staffing and role outage changes together',
        'apply-resolve': 'record a reviewed group of exception resolutions in one transaction',
        'preview-resolve': 'forecast the result of lifting one or more open exceptions together',
        'preview-depend': 'preview approvals and work affected by replacing direct prerequisites',
        'preview-retract': 'preview approvals and work affected by retracting one output',
        'preview-effort': 'preview one effort estimate and its effects on peers and deadlines',
        'preview-amend': 'forecast a correction to the latest report at its original wave',
        'preview-observation': 'forecast the effect of a cumulative work report before recording it',
        'observe': 'record dated cumulative effort and remaining estimates',
        'amend': 'correct the selected assignments’ latest observations at their original wave',
        'fork': 'copy an exact revision into a new scenario',
        'compare': 'compare staffing assumptions and assignment forecasts',
        'workers': 'set total parallel workers within the routing budget',
        'staff': 'limit available workers for a named role',
        'effort': 'set worker-waves required by an assignment',
        'outage': 'remove all capacity for a role for an inclusive range of waves',
        'remove-outage': 'remove a previously recorded outage window',
        'clear-deadline': 'remove the due wave from an assignment',
        'deadline': 'set a due wave for an assignment', 'accept': 'record acceptance of a ready output',
        'retract': 'invalidate an accepted output and its downstream acceptances',
        'depend': 'replace one assignment’s direct prerequisites and recheck affected acceptances',
        'open': 'open an owned exception and hold affected work', 'resolve': 'record an exception resolution',
        'preview-restore': 'review approvals, observations, holds and forecast changes before restoring',
        'restore': 'restore an earlier revision as a new auditable decision',
    }
    sub = {key: commands.add_parser(key, help=value, description=value) for key, value in names.items()}
    for key in ('review-recall', 'recall-signoff'):
        sub[key].add_argument('signoff_revision', type=int, help='revision that recorded the collective signoff')
        sub[key].add_argument('--source-scenario', help='origin scenario of the signoff (default: current)')
    sub['review-recall'].add_argument('--revision', type=int, required=True, help='pinned destination revision')
    sub['recall-signoff'].add_argument('--review-sha256', required=True, help='digest of the ready recall review')
    for key in ('review-acceptance', 'accept-batch'):
        sub[key].add_argument('assignments', nargs='+', help='2 to 64 distinct output assignment IDs')
    sub['review-acceptance'].add_argument('--revision', type=int, required=True, help='pinned planning revision')
    sub['accept-batch'].add_argument('--review-sha256', required=True, help='digest of the ready cohort review')
    sub['signoff-for'].add_argument('assignment')
    sub['target-timing'].add_argument('assignment')
    sub['target-timing'].add_argument('--finish-by', type=int, required=True)
    sub['transfer-options'].add_argument('assignment')
    for key in ('capacity-calendar', 'fit-work'):
        sub[key].add_argument('--first', type=int, required=True, help='first future wave')
        sub[key].add_argument('--last', type=int, required=True, help='last usable wave, inclusive')
    sub['fit-work'].add_argument('--need', nargs=2, action='append', required=True, metavar=('ROLE', 'COUNT'))
    sub['fit-work'].add_argument('--duration', type=int, required=True, help='waves needed')
    sub['fit-work'].add_argument('--max-gap', type=int, help='maximum idle waves between split segments')
    sub['fit-work'].add_argument('--split', action='store_true', help='find the earliest plan allowing interruptions')
    sub['owner-impact'].add_argument('--together', nargs='+', metavar='OWNER',
                                     help='preview lifting all open exceptions for these owners together')
    for key in ('acceptance-queue', 'signoff-for', 'owner-impact', 'target-timing', 'transfer-options', 'capacity-calendar', 'fit-work'):
        sub[key].add_argument('--revision', type=int, required=True, help='pinned planning revision')
    for key in ('review-transfer', 'transfer-role'):
        sub[key].add_argument('assignment')
        sub[key].add_argument('--to', required=True, help='incoming roster role')
    sub['review-transfer'].add_argument('--revision', type=int, help='pinned planning revision')
    effort_cases.arguments(sub['effort-case'])
    sub['effort-reconciliation'].add_argument('--revision', type=int, required=True, help='evidence revision')
    sub['effort-reconciliation'].add_argument('--calendar-revision', type=int, required=True)
    sub['commitment-outcomes'].add_argument('--require-met', action='append', default=[], metavar='ID',
                                              help='require recorded work to prove this commitment met (repeatable)')
    sub['commitment-outcomes'].add_argument('--since-revision', type=int,
                                             help='compare the same commitments at an earlier evidence revision')
    sub['commitment-outcomes'].add_argument('--commitment-revision', type=int, required=True)
    sub['commitment-outcomes'].add_argument('--revision', type=int, required=True,
                                             help='pinned evidence revision in this scenario')
    sub['review-fork'].add_argument('--revision', type=int, required=True, help='pinned destination revision')
    for key in ('review-date', 'adopt-date', 'review-fork'):
        sub[key].add_argument('source', help='direct fork containing the proposal')
        if key != 'review-fork':
            sub[key].add_argument('assignment')
        sub[key].add_argument('--source-revision', type=int, required=True)
    for command in ('deadline-relief', 'deadline-shift'):
        sub[command].add_argument('--protect', action='append', default=[], metavar='ID',
                                  help='keep this outstanding deadline fixed, repeat for additional dates')
        sub[command].add_argument('--revision', type=int, help='pin a saved scenario revision')
    sub['deadline-shift'].add_argument('--max-waves', type=int, required=True, help='inclusive extension limit, 1 to 12')
    sub['deadline-extension'].add_argument('assignment')
    sub['deadline-extension'].add_argument('--latest', type=int, required=True, help='inclusive latest acceptable due wave')
    sub['deadline-extension'].add_argument('--revision', type=int, help='pin a saved scenario revision')
    sub['deadline-staffing'].add_argument('--revision', type=int, help='pin a saved scenario revision')
    sub['deadline-check'].add_argument('--revision', type=int, help='pin a saved scenario revision')
    sub['deadline-check'].add_argument('--role-slot', help='increase this role cap by one within current staffing')
    sub['handoff-map'].add_argument('--revision', type=int, required=True)
    sub['handoff'].add_argument('--from-revision', type=int, required=True)
    sub['handoff'].add_argument('--revision', type=int, required=True, help='inclusive final revision')
    sub['handoff'].add_argument('--archive', action='store_true',
                                help='package up to 256 revisions as independently replayable handoffs in a ZIP')
    sub['handoff'].add_argument('--output', type=Path, required=True, help='new local evidence file')
    sub['init'].add_argument('plan', type=Path)
    sub['backup'].add_argument('--output', type=Path, required=True, help='new local database file')
    sub['observe'].add_argument('--expect-source-sha256', help='require the exact source digest from preview-observation')
    sub['amend'].add_argument('--expect-source-sha256', help='require the exact source digest from preview-amend')
    for key in ('observe', 'amend', 'preview-observation', 'preview-amend'):
        sub[key].add_argument('record', type=Path)
    for key in (*MUTATIONS, 'init', 'fork', 'adopt-date', 'transfer-role', 'accept-batch', 'recall-signoff'):
        sub[key].add_argument('--actor', required=True, help='operator recording the decision')
        sub[key].add_argument('--reason', required=True, help='reason for the decision')
    for key in (*MUTATIONS, 'adopt-date', 'transfer-role', 'accept-batch', 'recall-signoff'):
        sub[key].add_argument('--expect', type=int, required=True, help='expected current scenario revision')
    for key in ('show', 'history', 'compare', 'fork', 'review-date', 'review-rechecks'):
        sub[key].add_argument('--revision', type=int, required=key == 'fork', help='source scenario revision')
    sub['history'].add_argument('--limit', type=int, default=50)
    sub['fork'].add_argument('target')
    sub['compare'].add_argument('other')
    sub['compare'].add_argument('--other-revision', type=int)
    for key in ('restore', 'preview-restore'):
        sub[key].add_argument('from_revision', type=int)
    sub['preview-restore'].add_argument('--revision', type=int, help='review from this saved revision')
    sub['restore'].add_argument('--review-sha256', help='require this exact preview-restore decision')
    for key in ('staff', 'outage', 'remove-outage'):
        sub[key].add_argument('role')
    for key in ('effort', 'deadline', 'accept', 'retract', 'depend', 'open', 'clear-deadline',
                'preview-depend', 'preview-retract'):
        sub[key].add_argument('assignment')
    for key in ('workers', 'staff'):
        sub[key].add_argument('count', type=int)
    sub['effort'].add_argument('waves', type=int)
    sub['preview-effort'].add_argument('assignment')
    sub['preview-effort'].add_argument('waves', type=int)
    for key in ('effort-room', 'outage-starts'):
        sub[key].add_argument('--revision', type=int, required=True, help='pinned scenario revision')
        sub[key].add_argument('--finish-by', type=int, required=True, metavar='WAVE')
    sub['effort-room'].add_argument('assignment')
    sub['outage-starts'].add_argument('role')
    for flag in ('--duration', '--first', '--last'):
        sub['outage-starts'].add_argument(flag, type=int, required=True)
    sub['shortlist'].add_argument('--revision', type=int, required=True, help='reference deadline revision')
    sub['shortlist'].add_argument('--finish-by', type=int, required=True, metavar='WAVE')
    sub['shortlist'].add_argument('--candidate', nargs=2, action='append', required=True,
                                  metavar=('SCENARIO', 'REVISION'), help='repeat for each alternative')
    for key in ('preview-estimates', 'apply-estimates'):
        sub[key].add_argument('--set', dest='estimates', nargs=2, action='append', required=True,
                              metavar=('ID', 'WAVES'), help='repeat for distinct unobserved assignments')
    sub['preview-estimates'].add_argument('--revision', type=int, help='pin a saved revision')
    sub['apply-estimates'].add_argument('--review-sha256', required=True, help='digest from preview-estimates')
    sub['apply-staffing'].add_argument('--review-sha256', required=True, help='digest from preview-staffing')
    for key in ('preview-staffing', 'apply-staffing'):
        sub[key].add_argument('--workers', type=int, action='append', default=[], metavar='COUNT')
        sub[key].add_argument('--staff', nargs=2, action='append', default=[],
                              metavar=('ROLE', 'COUNT'), help='repeat for distinct roles')
        for option in ('--remove-outage', '--outage'):
            sub[key].add_argument(option, nargs=3, action='append', default=[],
                                  metavar=('ROLE', 'FIRST', 'LAST'),
                                  help='repeat for multiple windows, removals applied first')
    sub['apply-resolve'].add_argument('--review-sha256', required=True, help='digest from preview-resolve')
    sub['apply-resolve'].add_argument('keys', nargs='+', help='distinct open exception keys')
    sub['preview-resolve'].add_argument('keys', nargs='*', help='distinct open exception keys')
    sub['preview-resolve'].add_argument('--for-task', action='append', metavar='ID',
                                        help='select all direct and inherited holds by task, repeat for more tasks')
    for key in ('preview-effort', 'preview-observation', 'preview-amend', 'preview-depend',
                'preview-retract', 'preview-resolve', 'preview-staffing'):
        sub[key].add_argument('--revision', type=int, help='pin an existing scenario revision')
    sub['deadline'].add_argument('wave', type=int)
    for key in ('outage', 'remove-outage'):
        sub[key].add_argument('first', type=int)
        sub[key].add_argument('last', type=int)
    for key in ('depend', 'preview-depend'):
        sub[key].add_argument('--on', action='append', default=[], help='direct prerequisite (repeatable)')
    for key in ('open', 'resolve'):
        sub[key].add_argument('key')
    sub['open'].add_argument('--owner', required=True)
    return result


def main():
    args = parser().parse_args()
    try:
        output = run(args)
    except RecordError as error:
        print(json.dumps({'ok': False, **error.details()}))
        return 1
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError, RecursionError):
        print(json.dumps({'ok': False, 'reason': 'workspace or input is invalid, busy, or unreadable'}))
        return 1
    ok = not output.get('unmet_commitments')
    print(json.dumps({'ok': ok, **output}, ensure_ascii=True, sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
