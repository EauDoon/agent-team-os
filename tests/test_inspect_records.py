import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.inspect_records import (
    compare_audits,
    compare_plans,
    compare_evidence,
    inspect_audit,
    inspect_evidence,
    inspect_negotiation,
    inspect_plan,
    inspect_handoff,
)

ROOT = Path(__file__).resolve().parents[1]


class InspectionTests(unittest.TestCase):
    def test_new_inspection_cli_workflows_in_script_and_module_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = {'connect_version': 'agent-team-connect/v0.2', 'type': 'handoff', 'message_id': 'h1',
                       'correlation_id': 'tool-task', 'from': 'owner', 'to': 'maker',
                       'payload': {'role_brief': self.plan()['assignments'][1]['brief']}}
            response = {**handoff, 'type': 'response', 'message_id': 'r1', 'from': 'maker', 'to': 'owner',
                        'payload': {'accepted': False, 'refusal_reason': 'Scope gap.', 'next_step': 'Clarify scope.'}}
            for name, record in [('handoff', handoff), ('response', response)]:
                (root / (name + '.json')).write_text(json.dumps(record))
            cases = [(['plan', 'templates/routing-plan.json', '--blocked', 'requirements'], 'ready', []),
                     (['plan', 'templates/routing-plan.json', '--accepted', 'requirements', '--accepted', 'build',
                       '--invalidate', 'requirements'], 'invalidated', ['build', 'requirements']),
                     (['compare-evidence', 'templates/evidence-ledger.json', 'templates/evidence-ledger.json'], 'changed', False),
                     (['evidence', 'templates/evidence-ledger.json', '--as-of', '12-09-2026', '--max-age-days', '2'],
                      'unused_sources', []),
                     (['audit', 'templates/audit-closure.json', '--owner', 'maker'], 'owner_filter', 'maker'),
                     (['handoff', str(root / 'handoff.json'), str(root / 'response.json')], 'recorded_acceptance', False)]
            for entry in [['scripts/inspect_records.py'], ['-m', 'scripts.inspect_records']]:
                for args, key, expected in cases:
                    result = subprocess.run([sys.executable, *entry, *args], cwd=ROOT,
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout)['inspection'][key], expected)
            response['correlation_id'] = 'other'
            (root / 'response.json').write_text(json.dumps(response))
            result = subprocess.run([sys.executable, '-m', 'scripts.inspect_records', 'handoff',
                                     str(root / 'handoff.json'), str(root / 'response.json')],
                                    cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1)
            self.assertFalse(json.loads(result.stdout)['inspection']['contract_valid'])

    def test_evidence_date_gate_is_explicit_and_nonvacuous(self):
        source = json.loads((ROOT / 'templates/evidence-ledger.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ledger.json'
            def run(*args):
                path.write_text(json.dumps(source), encoding='utf-8')
                completed = subprocess.run([sys.executable, '-m', 'scripts.inspect_records', 'evidence',
                                            str(path), *args], cwd=ROOT, capture_output=True, text=True, timeout=10)
                return completed.returncode, json.loads(completed.stdout)
            age = ('--as-of', '10-09-2026', '--max-age-days', '1')
            self.assertEqual(run('--require-current')[0], 1)
            self.assertEqual(run(*age, '--require-current')[0], 0)
            for date, category in [('08-09-2026', 'stale_sources'), ('11-09-2026', 'future_sources'),
                                   ('unspecified', 'unknown_date_sources')]:
                source['sources'][0]['inspected_on'] = date
                code, report = run(*age, '--require-current')
                self.assertEqual((code, report['ok'], report['inspection']['all_source_dates_current']), (1, False, False))
                self.assertEqual(report['inspection']['freshness'][category], ['brief-a'])
                self.assertEqual(run(*age)[0], 0)
            source['sources'] = []
            for claim in source['claims']:
                claim.update(status='assumption', source_ids=[])
            code, report = run(*age, '--require-current')
            self.assertEqual((code, report['inspection']['all_source_dates_current']), (1, False))

    def connect_request(self):
        suite = json.loads((ROOT / 'conformance/connect/cases.json').read_text(encoding='utf-8'))
        return next(case['message'] for case in suite['cases'] if case['name'] == 'request-valid')

    def test_negotiation_reports_decision_and_conforming_payload(self):
        request = self.connect_request()
        accepted = inspect_negotiation(request, ['route', 'evidence-trace', 'bounded-scope'])
        self.assertEqual(accepted['missing'], [])
        self.assertEqual(accepted['negotiated'], ['bounded-scope', 'evidence-trace'])
        self.assertEqual(accepted['response_payload'],
                         {'accepted': True, 'negotiated_capabilities': ['bounded-scope', 'evidence-trace']})
        refused = inspect_negotiation(request, ['route'])
        self.assertEqual(refused['missing'], ['bounded-scope', 'evidence-trace'])
        self.assertEqual(refused['response_payload']['refusal_reason'],
                         'missing required capabilities: bounded-scope, evidence-trace')
        self.assertIn('grants no permission', refused['note'])
        handoff = {**request, 'type': 'handoff', 'payload': {'role_brief': self.plan()['assignments'][1]['brief']}}
        for record, advertised in [(handoff, ['route']), ({}, ['route']), (request, ['Route']),
                                   (request, ['route', 'route'])]:
            with self.assertRaises(ValueError):
                inspect_negotiation(record, advertised)

    def test_negotiation_cli_in_script_and_module_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / 'request.json'
            request.write_text(json.dumps(self.connect_request()), encoding='utf-8')
            handoff = root / 'handoff.json'
            handoff.write_text(json.dumps({**self.connect_request(), 'type': 'handoff',
                                           'payload': {'role_brief': self.plan()['assignments'][1]['brief']}}),
                               encoding='utf-8')
            cases = [([str(request), '--advertise', 'evidence-trace', '--advertise', 'bounded-scope'], 0, True),
                     ([str(request), '--advertise', 'evidence-trace'], 0, False),
                     ([str(handoff), '--advertise', 'route'], 1, None),
                     ([str(request), '--advertise', 'Bad Token'], 1, None)]
            for entry in [['scripts/inspect_records.py'], ['-m', 'scripts.inspect_records']]:
                for args, code, accepted in cases:
                    with self.subTest(entry=entry, args=args):
                        result = subprocess.run([sys.executable, *entry, 'negotiate', *args], cwd=ROOT,
                                                capture_output=True, text=True, timeout=10)
                        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                        self.assertEqual(result.stderr, '')
                        report = json.loads(result.stdout)
                        if accepted is None:
                            self.assertEqual(report['ok'], False)
                        else:
                            self.assertTrue(report['ok'])
                            self.assertIs(report['inspection']['response_payload']['accepted'], accepted)

    def test_handoff_pair_requires_matching_version_correlation_and_endpoints(self):
        handoff = {'connect_version': 'agent-team-connect/v0.2', 'type': 'handoff', 'message_id': 'h1',
                   'correlation_id': 'tool-task', 'from': 'owner', 'to': 'maker',
                   'payload': {'role_brief': self.plan()['assignments'][1]['brief']}}
        response = {**handoff, 'type': 'response', 'message_id': 'r1', 'from': 'maker', 'to': 'owner',
                    'payload': {'accepted': True}}
        self.assertTrue(inspect_handoff(handoff, response)['contract_valid'])
        for field, value in [('correlation_id', 'other'), ('from', 'other'), ('to', 'other'),
                             ('message_id', 'h1'), ('connect_version', 'agent-team-connect/v0.1')]:
            changed = {**response, field: value}
            result = inspect_handoff(handoff, changed)
            self.assertFalse(result['contract_valid'], field)
            self.assertTrue(result['recorded_acceptance'], field)
            self.assertEqual(result['handoff_binding'], 'unverified', field)
            self.assertNotIn('accepted', result)
        response['payload'] = {'accepted': False, 'refusal_reason': 'Outside scope.', 'next_step': 'Clarify scope.'}
        result = inspect_handoff(handoff, response)
        self.assertTrue(result['contract_valid'])
        self.assertFalse(result['recorded_acceptance'])
        self.assertEqual(result['handoff_binding'], 'unverified')
        self.assertNotIn('accepted', result)
        self.assertEqual(result['next_step'], 'Clarify scope.')

    def test_shared_correlation_does_not_establish_handoff_acceptance(self):
        for version in ('agent-team-connect/v0.1', 'agent-team-connect/v0.2'):
            h1 = {'connect_version': version, 'type': 'handoff', 'message_id': 'h1',
                  'correlation_id': 'c1', 'from': 'owner', 'to': 'maker',
                  'payload': {'role_brief': self.plan()['assignments'][1]['brief']}}
            h2 = copy.deepcopy(h1)
            h2['message_id'] = 'h2'
            h2['payload']['role_brief']['task'] = 'Build a different fictional tool.'
            # r1 records acceptance in c1, but neither wire version identifies h1 or h2.
            r1 = {**h1, 'type': 'response', 'message_id': 'r1', 'from': 'maker', 'to': 'owner',
                  'payload': {'accepted': True}}
            before = copy.deepcopy((h1, h2, r1))
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'response.json').write_text(json.dumps(r1))
                for handoff in (h1, h2):
                    result = inspect_handoff(handoff, r1)
                    self.assertTrue(result['contract_valid'])
                    self.assertNotIn('accepted', result)
                    self.assertTrue(result['recorded_acceptance'])
                    self.assertEqual(result['handoff_binding'], 'unverified')
                    (root / 'handoff.json').write_text(json.dumps(handoff))
                    for entry in (['scripts/inspect_records.py'], ['-m', 'scripts.inspect_records']):
                        process = subprocess.run([sys.executable, *entry, 'handoff', str(root / 'handoff.json'),
                                                  str(root / 'response.json')], cwd=ROOT,
                                                 capture_output=True, text=True, timeout=5)
                        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                        self.assertEqual(json.loads(process.stdout), {'ok': True, 'inspection': result})
            self.assertEqual((h1, h2, r1), before)

    def test_audit_owner_filter_cannot_hide_global_closure_failures(self):
        report = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        report['findings'][0]['disposition'] = 'open'
        other = copy.deepcopy(report['findings'][0])
        other.update(id='second', owner='analyst', disposition='resolved')
        report['findings'].append(other)
        result = inspect_audit(report, owner='analyst')
        self.assertEqual(result['remediation_queue'], [])
        self.assertEqual(result['total_remediation_count'], 1)
        self.assertFalse(result['closure_ready'])
        self.assertFalse(result['contract_valid'])
        with self.assertRaises(ValueError):
            inspect_audit(report, owner='unknown')

    def test_evidence_freshness_is_explicit_and_flags_unknown_or_future_dates(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        self.assertEqual(inspect_evidence(ledger, as_of='11-09-2026', max_age_days=2)['freshness']['stale_sources'], [])
        result = inspect_evidence(ledger, as_of='12-09-2026', max_age_days=2)
        self.assertEqual(result['freshness']['stale_sources'], ['brief-a', 'brief-b'])
        self.assertEqual(result['affected_claims'][0]['id'], 'support-hours')
        ledger['sources'][0]['inspected_on'] = 'yesterday'
        ledger['sources'][1]['inspected_on'] = '13-09-2026'
        result = inspect_evidence(ledger, as_of='12-09-2026', max_age_days=2)['freshness']
        self.assertEqual(result['unknown_date_sources'], ['brief-a'])
        self.assertEqual(result['future_sources'], ['brief-b'])
        for options in [{'as_of': '12-09-2026'}, {'max_age_days': 2},
                        {'as_of': '31-02-2026', 'max_age_days': 2},
                        {'as_of': '12-09-2026', 'max_age_days': -1}]:
            with self.assertRaises(ValueError):
                inspect_evidence(ledger, **options)

    def test_locator_minimum_applies_to_each_selected_claim_without_replacing_other_checks(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        claim = ledger['claims'][0]
        claim['status'] = 'supported'
        ledger['claims'].append(dict(claim, id='solo', source_ids=['brief-b']))
        options = {'required_claims': ['support-hours', 'solo'], 'min_locators': 2}
        report = inspect_evidence(ledger, **options)
        self.assertEqual([(r['ready'], r['distinct_locators']) for r in report['required_claims']],
                         [(True, 2), (False, 1)])
        self.assertFalse(inspect_evidence(ledger, ['brief-a'], **options)['required_claims'][0]['ready'])
        ledger['sources'][1]['locator'] = ledger['sources'][0]['locator'] + ' '
        self.assertFalse(inspect_evidence(ledger, **options)['required_claims'][0]['ready'])
        with self.assertRaises(ValueError):
            inspect_evidence(ledger, min_locators=1)

    def test_handoff_collects_overdue_and_upcoming_work_only_for_selected_claims(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        ledger['claims'][0]['status'] = 'supported'
        ledger['sources'][1]['inspected_on'] = '11-09-2026'
        ledger['sources'].append(dict(ledger['sources'][0], id='unused'))
        options = dict(max_age_days=2, required_claims=['support-hours'], expiring_within=3,
                       require_through='14-09-2026')
        report = inspect_evidence(ledger, as_of='12-09-2026', **options)
        self.assertEqual(report['refresh_plan'], [
            {'id': 'brief-a', 'days_until_stale': 0, 'claim_ids': ['support-hours']},
            {'id': 'brief-b', 'days_until_stale': 2, 'claim_ids': ['support-hours']}])
        self.assertFalse(report['required_claims'][0]['ready'])
        self.assertEqual([row['id'] for row in report['freshness']['expiring_sources']], ['brief-b'])
        later = inspect_evidence(ledger, as_of='13-09-2026', **options)
        self.assertEqual([row['days_until_stale'] for row in later['refresh_plan']], [-1, 1])

    def test_stop_on_continuing_escalations_only(self):
        report = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        report['recommendation'] = 'revise'
        item = report['findings'][0]
        item.update(disposition='open', severity='minor', checked_revision='', recheck_evidence='')
        higher = dict(item, severity='blocking', owner='second')
        revised = dict(report, findings=[higher, dict(higher, id='new')])
        for before, after in [(revised, report), (report, report)]:
            self.assertEqual(compare_audits(before, after, fail_on_escalation=True)['escalated_findings'], [])
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / 'a', Path(folder) / 'b'
            a.write_text(json.dumps(report), encoding='utf-8')
            b.write_text(json.dumps(revised), encoding='utf-8')
            cmd = [sys.executable, 'scripts/inspect_records.py', 'compare-audits', a, b, '--fail-on-reopen']
            self.assertEqual(subprocess.run(cmd, cwd=ROOT, capture_output=True).returncode, 0)
            run = subprocess.run([*cmd, '--fail-on-escalation'], cwd=ROOT, capture_output=True)
            self.assertEqual(run.returncode, 1)
            changes = json.loads(run.stdout)['inspection']['escalated_findings']
            self.assertEqual([c['after']['id'] for c in changes], [item['id']])
            self.assertEqual(changes[0]['after']['owner'], 'second')

    def test_selected_handoff_distinguishes_today_from_the_first_stale_day(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        claim = ledger['claims'][0]
        claim['status'] = 'supported'
        ledger['claims'].extend(dict(claim, id=key, source_ids=['brief-a']) for key in ['other', 'unused'])
        ledger['sources'][1]['inspected_on'] = '10-09-2026'
        options = dict(as_of='11-09-2026', max_age_days=2, required_claims=['support-hours', 'other'])
        report = inspect_evidence(ledger, **options, require_through='12-09-2026', expiring_within=2)
        self.assertTrue(all(row['ready'] for row in report['required_claims']))
        self.assertEqual(report['refresh_plan'], [
            {'id': 'brief-a', 'days_until_stale': 1, 'claim_ids': ['other', 'support-hours']}])
        self.assertEqual(len(report['freshness']['expiring_sources']), 2)
        longer = inspect_evidence(ledger, **options, require_through='13-09-2026', expiring_within=1)
        self.assertEqual(len(longer['refresh_plan']), 2)
        self.assertEqual(len(longer['freshness']['expiring_sources']), 1)
        self.assertEqual(inspect_evidence(ledger, **options, require_through='11-09-2026')['refresh_plan'], [])
        with self.assertRaises(ValueError):
            inspect_evidence(ledger, **options, require_through='10-09-2026')
        with self.assertRaises(ValueError):
            inspect_evidence(ledger, require_through='12-09-2026')

    def test_compare_catches_location_loss_even_if_support_ids_remain(self):
        old = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        claim = old['claims'][0]
        claim['status'] = 'supported'
        old['claims'].append(dict(claim, id='solo', source_ids=['brief-a']))
        new = copy.deepcopy(old)
        new['sources'][1]['locator'] = new['sources'][0]['locator'] + ' '
        self.assertEqual(compare_evidence(old, new, preserve_locators=2)['locator_losses'],
                         [{'id': 'support-hours', 'before': 2, 'after': 1}])
        self.assertFalse(compare_evidence(old, new, preserve_locators=3)['locator_losses'])
        new['claims'][0]['status'] = 'conflicting'
        report = compare_evidence(old, new, preserve_locators=2, include_support=True)
        self.assertFalse(report['locator_losses'])
        self.assertEqual(report['support_changes']['downgraded'][0]['id'], 'support-hours')
        with self.assertRaises(ValueError):
            compare_evidence(old, new, preserve_locators=0)

    def test_forecast_includes_last_current_day_and_excludes_unusable_dates(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        ledger['sources'][0]['inspected_on'] = '10-09-2026'
        options = {'as_of': '11-09-2026', 'max_age_days': 2, 'expiring_within': 1}
        report = inspect_evidence(ledger, **options)
        self.assertEqual(report['affected_claims'], [])
        self.assertEqual(report['freshness']['expiring_sources'],
                         [{'id': 'brief-b', 'days_until_stale': 1, 'claim_ids': ['support-hours']}])
        for value in ('12-09-2026', '08-09-2026', 'missing'):
            ledger['sources'][1]['inspected_on'] = value
            self.assertEqual(inspect_evidence(ledger, **options)['freshness']['expiring_sources'], [])
        for invalid in ({'expiring_within': 2}, dict(options, expiring_within=0)):
            with self.assertRaises(ValueError):
                inspect_evidence(ledger, **invalid)

    def test_selected_claims_need_recorded_support_and_unflagged_references(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text(encoding='utf-8'))
        ledger['claims'].append(dict(ledger['claims'][0], id='site', status='supported', source_ids=['brief-a']))
        ledger['sources'][1]['inspected_on'] = '01-08-2026'
        options = {'as_of': '10-09-2026', 'max_age_days': 1, 'required_claims': ['site', 'support-hours']}
        report = inspect_evidence(ledger, **options)
        self.assertEqual([row['ready'] for row in report['required_claims']], [True, False])
        self.assertEqual(report['required_claims'][1]['review_sources'], ['brief-b'])
        changed = inspect_evidence(ledger, ['brief-a'], **options)
        self.assertEqual(changed['required_claims'][0]['review_sources'], ['brief-a'])
        self.assertFalse(changed['required_claims'][0]['ready'])
        for bad in (['missing'], ['site', 'site']):
            with self.assertRaises(ValueError):
                inspect_evidence(ledger, required_claims=bad)

    def test_compare_carries_only_unaffected_prior_acceptances(self):
        earlier = ROOT / 'templates/routing-plan.json'
        plan = json.loads(earlier.read_text())
        with tempfile.TemporaryDirectory() as directory:
            after = Path(directory) / 'current.json'

            def run(*accepted):
                after.write_text(json.dumps(plan), encoding='utf-8')
                command = [sys.executable, str(ROOT / 'scripts/inspect_records.py'), 'compare-plans', earlier, after]
                for key in accepted:
                    command.extend(['--accepted', key])
                proc = subprocess.run(command, text=True, capture_output=True)
                return json.loads(proc.stdout)

            keys = ('requirements', 'build', 'review')
            self.assertNotIn('current_plan', run()['inspection'])
            self.assertEqual(run(*keys)['inspection']['current_plan']['ready'], [])
            self.assertFalse(run('build')['ok'])
            self.assertFalse(run('requirements', 'requirements')['ok'])
            plan['assignments'][1]['brief']['task'] = 'Rebuild with the revised inputs.'
            result = run(*keys)['inspection']
            self.assertEqual(result['current_plan']['accepted'], ['requirements'])
            self.assertEqual(result['current_plan']['ready'], ['build'])
            self.assertEqual(result['reopened_acceptances'], ['build', 'review'])
            plan['assignments'][-1]['id'] = 'new-review'
            self.assertEqual(run(*keys)['inspection']['removed_acceptances'], ['review'])
            plan['objective'] = 'Revised objective.'
            self.assertEqual(run(*keys)['inspection']['current_plan']['accepted'], [])

    def test_gate_selected_claims_against_the_previous_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = Path(directory) / 'before.json'
            revised = Path(directory) / 'after.json'
            ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
            ledger['claims'][0].update(status='supported', source_ids=['brief-a'])
            previous.write_text(json.dumps(ledger), encoding='utf-8')

            def run(*options):
                revised.write_text(json.dumps(ledger), encoding='utf-8')
                proc = subprocess.run([sys.executable, str(ROOT / 'scripts/inspect_records.py'),
                                       'compare-evidence', previous, revised, *options],
                                      text=True, capture_output=True)
                return proc.returncode, json.loads(proc.stdout)

            select = ('--require-stable-claim', 'support-hours')
            ledger['sources'][1]['revision'] = 'next'
            self.assertEqual(run(*select)[0], 0)
            ledger['sources'][0]['revision'] = 'changed'
            self.assertEqual(run('--fail-on-support-loss')[0], 0)
            code, data = run(*select, '--fail-on-support-loss')
            self.assertEqual(code, 1)
            row = data['inspection']['required_claims'][0]
            self.assertFalse(row['ready'])
            self.assertTrue(row['needs_recheck'])
            self.assertEqual(row['review_sources'], ['brief-a'])
            ledger['sources'][0]['revision'] = 'fixture-1'
            ledger['claims'][0]['statement'] = 'Revised claim.'
            self.assertEqual(run(*select)[0], 1)
            self.assertEqual(run(*select, *select)[0], 1)
            self.assertEqual(run('--require-stable-claim', 'missing')[0], 1)

    def test_support_transitions_distinguish_removals_downgrades_and_gains(self):
        before = json.loads((ROOT / 'templates/evidence-ledger.json').read_text(encoding='utf-8'))
        support = dict(before['claims'][0], status='supported', source_ids=['brief-a'])
        before['claims'].extend(dict(support, id=key) for key in ['lost', 'downgraded'])
        after = copy.deepcopy(before)
        after['claims'] = [dict(support, id='added'), support, dict(support, id='downgraded',
                                                                    status='unsupported', source_ids=[])]
        result = compare_evidence(before, after, include_support=True)
        changes = result.pop('support_changes')
        self.assertEqual(result, compare_evidence(before, after))
        self.assertEqual([row['id'] for row in changes['gained']], ['added', 'support-hours'])
        self.assertEqual(changes['downgraded'][0]['after'], 'unsupported')
        self.assertEqual(changes['removed'], [{'id': 'lost', 'before': 'supported', 'after': None,
                                               'next_step': None}])

    def test_evidence_comparison_tracks_revisions_and_claim_edits(self):
        before = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        after = copy.deepcopy(before)
        after['sources'].reverse()
        self.assertFalse(compare_evidence(before, after)['changed'])
        after['sources'][0]['revision'] = 'fixture-2'
        result = compare_evidence(before, after)
        self.assertEqual(result['sources_changed'], ['brief-b'])
        self.assertEqual(result['recheck_claims'], ['support-hours'])
        after['claims'][0]['statement'] = 'Revised fictional support claim.'
        self.assertEqual(compare_evidence(before, after)['claims_changed'], ['support-hours'])
        after['sources'].pop(0)
        after['claims'][0].update(status='unsupported', source_ids=[])
        self.assertEqual(compare_evidence(before, after)['sources_removed'], ['brief-b'])

    def test_evidence_freshness_accepts_zero_padded_four_digit_years(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        for source in ledger['sources']:
            source['inspected_on'] = '31-12-0999'
        result = inspect_evidence(ledger, as_of='01-01-1000', max_age_days=1)
        self.assertEqual(result['freshness']['unknown_date_sources'], [])
        self.assertEqual(result['freshness']['stale_sources'], [])
        result = inspect_evidence(ledger, as_of='31-12-0999', max_age_days=0)
        self.assertEqual(result['freshness']['unknown_date_sources'], [])
        self.assertEqual(result['affected_claims'], [])

    def test_plan_changes_trace_rework_through_old_and_new_dependencies(self):
        before = self.plan()
        after = copy.deepcopy(before)
        after['assignments'][0]['brief']['task'] = 'Revise the acceptance checks.'
        self.assertEqual(compare_plans(before, after)['recheck_assignments'], ['build', 'requirements', 'review'])
        after = copy.deepcopy(before)
        after['assignments'][1]['depends_on'] = []
        self.assertEqual(compare_plans(before, after)['recheck_assignments'], ['build', 'review'])
        after = copy.deepcopy(before)
        after['objective'] = 'Create a revised fictional internal tool.'
        self.assertEqual(len(compare_plans(before, after)['recheck_assignments']), 3)
        self.assertEqual(compare_plans(before, before)['recheck_assignments'], [])

    def test_ready_batches_observe_declared_parallel_budget(self):
        plan = self.plan()
        for item in plan['assignments']:
            item['depends_on'] = []
        self.assertEqual(inspect_plan(plan)['ready_batches'], [['build', 'requirements'], ['review']])
        plan['budget']['max_parallel'] = 1
        self.assertEqual(inspect_plan(plan)['ready_batches'], [['build'], ['requirements'], ['review']])
        plan['budget']['max_parallel'] = 1.0
        self.assertEqual(inspect_plan(plan)['ready_batches'], [['build'], ['requirements'], ['review']])
        del plan['budget']
        self.assertIsNone(inspect_plan(plan)['ready_batches'])
        self.assertEqual(inspect_plan(self.plan(), blocked=['requirements'])['ready_batches'], [])

    def test_invalidating_an_input_reopens_all_accepted_dependents(self):
        result = inspect_plan(self.plan(), ['requirements', 'build', 'review'], invalidate=['build'])
        self.assertEqual(result['accepted'], ['requirements'])
        self.assertEqual(result['invalidated'], ['build', 'review'])
        self.assertEqual(result['ready'], ['build'])
        for invalid in [['unknown'], ['build', 'build'], ['review']]:
            with self.assertRaises(ValueError):
                inspect_plan(self.plan(), ['requirements', 'build'], invalidate=invalid)

    def test_blocked_work_excludes_downstream_readiness(self):
        plan = self.plan()
        before = copy.deepcopy(plan)
        result = inspect_plan(plan, blocked=['requirements'])
        self.assertEqual(result['ready'], [])
        self.assertEqual(result['blocked'], ['requirements'])
        self.assertEqual(result['blocked_dependents'], ['build', 'review'])
        self.assertEqual(plan, before)
        for blocked in [['missing'], ['build', 'build'], ['requirements']]:
            with self.assertRaises(ValueError):
                inspect_plan(plan, ['requirements'], blocked=blocked)

    def test_audit_inspection_exposes_stale_closure_and_significant_failures(self):
        report = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        self.assertTrue(inspect_audit(report)['closure_ready'])
        result = inspect_audit(report, 'fictional-tool-r3')
        self.assertFalse(result['closure_ready'])
        self.assertEqual(result['remediation_queue'][0]['action'], 'recheck-current-revision')
        report['findings'][0]['disposition'] = 'open'
        result = inspect_audit(report)
        self.assertFalse(result['contract_valid'])
        self.assertFalse(result['closure_ready'])
        self.assertEqual(result['remediation_queue'][0]['owner'], 'maker')

    def test_significant_risk_is_queued_for_pass_and_minor_risk_stays_visible(self):
        report = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        risk = report['findings'][0]
        risk['disposition'] = 'accepted_risk'
        report['findings'].append(dict(risk, id='minor-risk', severity='minor', owner='reader'))
        result = inspect_audit(report, owner='reader')
        self.assertEqual(result['remediation_queue'], [])
        self.assertEqual(result['outstanding_by_owner'], {'maker': {'blocking': 0, 'material': 1, 'minor': 0}})
        all_owners = inspect_audit(report)
        self.assertEqual([item['id'] for item in all_owners['accepted_risks']], [risk['id'], 'minor-risk'])
        self.assertEqual(all_owners['remediation_queue'][0]['action'], 'review-significant-risk')

    def test_audit_gate_and_snapshot_comparison_cli(self):
        original = ROOT / 'templates/audit-closure.json'
        report = json.loads(original.read_text())
        def inspect(*args):
            process = subprocess.run([sys.executable, 'scripts/inspect_records.py', *args], cwd=ROOT,
                                     capture_output=True, text=True, timeout=10)
            return process.returncode, json.loads(process.stdout)
        with tempfile.TemporaryDirectory() as directory:
            after = Path(directory) / 'after.json'
            report['recommendation'] = 'revise'
            report['findings'][0].update(disposition='open', owner='analyst')
            report['findings'].append(dict(report['findings'][0], id='new-risk'))
            after.write_text(json.dumps(report))
            self.assertEqual(inspect('audit', str(original), '--require-ready')[0], 0)
            self.assertEqual(inspect('audit', str(after))[0], 0)
            code, outcome = inspect('audit', str(after), '--require-ready', '--owner', 'analyst')
            self.assertEqual((code, outcome['ok'], outcome['inspection']['contract_valid']), (1, False, True))
            self.assertEqual(inspect('audit', str(original), '--target-revision', 'r3', '--require-ready')[0], 1)
            code, outcome = inspect('compare-audits', str(original), str(after))
            delta = outcome['inspection']
            self.assertEqual(code, 0)
            self.assertEqual(delta['findings_added'], ['new-risk'])
            self.assertEqual(delta['report_fields_changed'], ['recommendation'])
            self.assertEqual(delta['findings_changed'][0]['fields'], ['disposition', 'owner'])
            self.assertEqual(inspect('compare-audits', str(after), str(original))[1]['inspection']['findings_removed'],
                             ['new-risk'])
            code, tracked = inspect('compare-audits', str(after), str(original), '--require-tracked')
            self.assertEqual(code, 1)
            self.assertEqual(tracked['inspection']['untracked_findings'], [
                dict(id='new-risk', owner='analyst', severity='material', action='address-finding')])
            self.assertEqual(inspect('compare-audits', str(after), str(after), '--require-tracked')[0], 0)
            report['findings'][1]['disposition'] = 'resolved'
            after.write_text(json.dumps(report))
            self.assertEqual(inspect('compare-audits', str(after), str(original), '--require-tracked')[0], 0)
            report['findings'][1]['checked_revision'] = 'older'
            after.write_text(json.dumps(report))
            self.assertEqual(inspect('compare-audits', str(after), str(original), '--require-tracked')[0], 1)
            report['findings'].append(report['findings'][0])
            after.write_text(json.dumps(report))
            self.assertEqual(inspect('compare-audits', str(original), str(after))[0], 1)

    def test_reopened_resolution_checks_the_revision_and_excludes_new_work(self):
        original = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        row = original['findings'][0]
        original.update(recommendation='revise', findings=[
            row, dict(row, id='waiting', disposition='open'), dict(row, id='risk', disposition='accepted_risk')])
        revised = dict(original, target_revision='r3', findings=[
            row, dict(row, id='risk', disposition='open'), dict(row, id='new', disposition='open')])
        delta = compare_audits(original, revised, require_tracked=True, fail_on_reopen=True)
        self.assertEqual(delta['reopened_findings'], [
            dict(id=row['id'], severity=row['severity'], owner=row['owner'], action='recheck-current-revision')])
        self.assertEqual([r['id'] for r in delta['untracked_findings']], ['waiting'])
        self.assertEqual(compare_audits(revised, revised, fail_on_reopen=True)['reopened_findings'], [])
        revised['findings'][0] = dict(row, disposition='open', owner='reader')
        reopened = compare_audits(original, revised, fail_on_reopen=True)['reopened_findings']
        self.assertEqual([(r['owner'], r['action']) for r in reopened], [('reader', 'address-finding')])
        revised['findings'][0] = dict(row, checked_revision='r3')
        self.assertEqual(compare_audits(original, revised, fail_on_reopen=True)['reopened_findings'], [])

    def test_compare_audit_queues_when_snapshot_or_ownership_changes(self):
        a = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        row = a['findings'][0]
        a.update(recommendation='revise', findings=[row, dict(row, id='work', disposition='open'),
                                                   dict(row, id='removed', disposition='open')])
        b = dict(a, target_revision='r3', findings=[row, dict(a['findings'][1], owner='reader')])
        changes = compare_audits(a, b)['remediation_changes']
        self.assertEqual(changes['entered'][0]['action'], 'recheck-current-revision')
        self.assertEqual(changes['left'][0]['id'], 'removed')
        self.assertIsNone(changes['left'][0]['disposition'])
        self.assertEqual(changes['updated'][0]['before']['owner'], 'maker')
        self.assertEqual(changes['updated'][0]['after']['owner'], 'reader')
        self.assertFalse(any(compare_audits(a, a)['remediation_changes'].values()))

    def test_personal_clearance_cannot_override_global_requirements(self):
        a = json.loads((ROOT / 'templates/audit-closure.json').read_text())
        a['recommendation'] = 'revise'
        a['findings'].append(dict(a['findings'][0], id='work', owner='reader', disposition='open'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'review.json'
            path.write_text(json.dumps(a))
            def check(*flags):
                cmd = [sys.executable, 'scripts/inspect_records.py', 'audit', str(path), '--require-clear', *flags]
                return subprocess.run(cmd, cwd=ROOT, capture_output=True).returncode

            self.assertEqual(check('--owner', 'maker'), 0)
            self.assertEqual(check('--owner', 'reader'), 1)
            self.assertEqual(check('--owner', 'maker', '--require-ready'), 1)
            self.assertEqual(check('--owner', 'maker', '--target-revision', 'r3'), 1)
            self.assertEqual(check(), 1)
            a['recommendation'] = 'pass'
            path.write_text(json.dumps(a))
            self.assertEqual(check('--owner', 'maker'), 1)

    def test_invalid_audit_cli_keeps_actionable_queue_with_failure_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            report = json.loads((ROOT / 'templates/audit-closure.json').read_text())
            report['findings'][0]['disposition'] = 'open'
            path = Path(directory) / 'audit.json'
            path.write_text(json.dumps(report))
            result = subprocess.run([sys.executable, '-m', 'scripts.inspect_records', 'audit', str(path)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload['ok'])
            self.assertTrue(payload['inspection']['remediation_queue'])

    def test_evidence_impact_preserves_status_and_tracks_unused_sources(self):
        ledger = json.loads((ROOT / 'templates/evidence-ledger.json').read_text())
        extra = copy.deepcopy(ledger['sources'][0])
        extra['id'] = 'unused'
        ledger['sources'].append(extra)
        before = copy.deepcopy(ledger)
        result = inspect_evidence(ledger, ['brief-a'])
        self.assertEqual(result['source_claims']['brief-a'], ['support-hours'])
        self.assertEqual(result['affected_claims'][0]['status'], 'conflicting')
        self.assertEqual(result['unused_sources'], ['unused'])
        self.assertEqual(ledger, before)
        with self.assertRaises(ValueError):
            inspect_evidence(ledger, ['unknown'])

    def test_evidence_cli_shows_reinspection_work(self):
        result = subprocess.run([sys.executable, 'scripts/inspect_records.py', 'evidence',
                                 'templates/evidence-ledger.json', '--changed-source', 'brief-b'],
                                cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)['inspection']
        self.assertEqual(report['affected_claims'][0]['id'], 'support-hours')
        self.assertTrue(report['unresolved_claims'][0]['next_step'])

    def test_plan_comparison_surfaces_scope_changes_and_ignores_order(self):
        before = self.plan()
        after = copy.deepcopy(before)
        after['assignments'].reverse()
        self.assertFalse(compare_plans(before, after)['changed'])
        maker = next(item for item in after['assignments'] if item['id'] == 'build')
        maker['write_resources'].append('tests')
        maker['brief']['access_scope'] = 'Read supplied files; write src and tests.'
        result = compare_plans(before, after)
        self.assertTrue(result['changed'])
        change = result['assignment_changes'][0]
        self.assertEqual(change['write_resources_added'], ['tests'])
        self.assertIn('access_scope', change['brief_changes'])
        self.assertEqual(before['assignments'][1]['write_resources'], ['src'])

    def test_plan_comparison_ignores_a_change_of_unicode_normalization_form(self):
        before = self.plan()
        maker = next(item for item in before['assignments'] if item['id'] == 'build')
        maker['write_resources'] = ['src/caf\u00e9.py']
        after = copy.deepcopy(before)
        next(item for item in after['assignments'] if item['id'] == 'build')['write_resources'] = ['SRC/cafe\u0301.py']
        self.assertFalse(compare_plans(before, after)['changed'])

    def test_comparison_cli_shows_removed_assignment_and_rejects_invalid_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / 'before.json', Path(directory) / 'after.json'
            plan = self.plan()
            before.write_text(json.dumps(plan))
            plan['assignments'].pop()
            after.write_text(json.dumps(plan))
            command = [sys.executable, '-m', 'scripts.inspect_records', 'compare-plans', str(before), str(after)]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)['inspection']['assignments_removed'], ['review'])
            plan['assignments'][0]['depends_on'] = ['build']
            after.write_text(json.dumps(plan))
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1)

    def plan(self):
        return json.loads((ROOT / 'templates/routing-plan.json').read_text())

    def test_readiness_uses_accepted_dependencies_without_mutation(self):
        plan = self.plan()
        before = copy.deepcopy(plan)
        result = inspect_plan(plan, ['requirements'])
        self.assertEqual(result['ready'], ['build'])
        self.assertEqual(result['stages'], [['requirements'], ['build'], ['review']])
        self.assertEqual(result['waiting'], [{'id': 'review', 'unaccepted_dependencies': ['build']}])
        self.assertEqual(plan, before)

    def test_unknown_duplicate_and_premature_acceptance_fail(self):
        for accepted in [['unknown'], ['build'], ['requirements', 'requirements']]:
            with self.assertRaises(ValueError):
                inspect_plan(self.plan(), accepted)

    def test_actual_inspection_cli_in_both_modes(self):
        for entry in [['scripts/inspect_records.py'], ['-m', 'scripts.inspect_records']]:
            result = subprocess.run([sys.executable, *entry, 'plan', 'templates/routing-plan.json',
                                     '--accepted', 'requirements'], cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)['inspection']['ready'], ['build'])


if __name__ == '__main__':
    unittest.main()
