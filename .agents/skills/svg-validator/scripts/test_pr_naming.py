#!/usr/bin/env python3
"""Regression cases for icon names, PR retrieval and the registry cross-check."""

import base64
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from collect_local_changes import collect as collect_local
from fetch_pr_svgs import collect
from inspect_pr_naming import inspect


HEAD = 'a' * 40
BASE = 'c' * 40
MERGE_BASE = 'd' * 40
PR_URL = 'https://github.com/example/payment_icons/pull/1'
ICONS = 'app/assets/images/payment_icons/'
TITLED_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><title id="pi-netsqr">%s</title></svg>'
BASE_REGISTRY = b'- name: netsqr\n  label: NETS QR\n  group: other\n- name: apple_pay\n  label: Apple Pay\n  group: wallets\n'


def manifest(filename='netsqr.svg', status='modified', registry_changed=False, head_icons=None, previous=None):
    return {
        'head_sha': HEAD,
        'merge_base_sha': MERGE_BASE,
        'svg_files': [{'path': ICONS + filename, 'status': status, 'previous_filename': previous}],
        'deleted_svg_files': [],
        'payment_icons_registry': {'path': 'db/payment_icons.yml', 'changed': registry_changed, 'status': 'modified' if registry_changed else None, 'head': {'local_path': 'h'}, 'base': {'local_path': 'b'}},
        'head_icon_files': [ICONS + name for name in (head_icons or ['netsqr.svg', 'apple_pay.svg', filename])],
        'base_icon_files': [ICONS + 'netsqr.svg', ICONS + 'apple_pay.svg'],
    }


def blob(raw):
    sha = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    return sha, {'encoding': 'base64', 'sha': sha, 'size': len(raw), 'content': base64.b64encode(raw).decode()}


def fake_api(registry=True, filename='netsqr.svg', corrupt_registry=False, moving_head=False, head_registry=None, svg_changed=True, svg=b'<svg/>\n'):
    if head_registry is None:
        head_registry = BASE_REGISTRY.replace(b'\n', b'\r\n') if registry else BASE_REGISTRY
    files, blobs = [], {}
    svg_sha, svg_blob = blob(svg)
    blobs[svg_sha] = svg_blob
    if svg_changed:
        files.append({'filename': ICONS + filename, 'status': 'modified', 'sha': svg_sha})
    head_sha, head_blob = blob(head_registry)
    base_sha, base_blob = blob(BASE_REGISTRY)
    blobs[head_sha], blobs[base_sha] = head_blob, base_blob
    if corrupt_registry:
        blobs[head_sha] = dict(head_blob, content=base64.b64encode(b'changed').decode())
    if registry:
        files.append({'filename': 'db/payment_icons.yml', 'status': 'modified', 'sha': head_sha})
    trees = {
        HEAD: [{'path': 'db/payment_icons.yml', 'type': 'blob', 'sha': head_sha}, {'path': ICONS + filename, 'type': 'blob', 'sha': svg_sha},
               {'path': ICONS + 'apple_pay.svg', 'type': 'blob', 'sha': svg_sha}],
        MERGE_BASE: [{'path': 'db/payment_icons.yml', 'type': 'blob', 'sha': base_sha}, {'path': ICONS + 'netsqr.svg', 'type': 'blob', 'sha': svg_sha},
                     {'path': ICONS + 'apple_pay.svg', 'type': 'blob', 'sha': svg_sha}],
    }
    pr_calls = 0

    def api(endpoint, paginate=False):
        nonlocal pr_calls
        if '/files?' in endpoint:
            return [files]
        if '/git/blobs/' in endpoint:
            return blobs[endpoint.rsplit('/', 1)[-1]]
        if '/git/trees/' in endpoint:
            return {'truncated': False, 'tree': trees[endpoint.split('/git/trees/')[1].split('?')[0]]}
        if '/compare/' in endpoint:
            return {'merge_base_commit': {'sha': MERGE_BASE}}
        pr_calls += 1
        return {'head': {'sha': 'b' * 40 if moving_head and pr_calls > 1 else HEAD}, 'base': {'sha': BASE}, 'changed_files': len(files), 'title': 'Icon update'}

    return api


class NamingTests(unittest.TestCase):
    def test_matching_name_ignores_human_label(self):
        result = inspect(manifest(registry_changed=True), b'- name: netsqr\n  label: NETS QR\n  group: other\n- name: apple_pay\n  label: Apple Pay\n  group: wallets\n', BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['result'], 'PASS')
        self.assertEqual(result['result'], 'PASS')

    def test_new_camel_case_after_digit_passes(self):
        registry = BASE_REGISTRY + b'- name: visa2Card\n  label: Visa 2 Card\n  group: credit_cards\n'
        result = inspect(manifest('visa2Card.svg', 'added', True), registry, BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['name_rule']['status'], 'pass')
        self.assertEqual(result['result'], 'PASS')

    def test_new_camel_case_without_digit_fails(self):
        registry = BASE_REGISTRY + b'- name: applePay\n  label: Apple Pay\n  group: wallets\n'
        result = inspect(manifest('applePay.svg', 'added', True), registry, BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['name_rule']['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def test_new_underscore_and_hyphen_fail(self):
        for name in ('amazon_pay', 'amazon-pay'):
            registry = BASE_REGISTRY + f'- name: {name}\n  label: Amazon Pay\n  group: wallets\n'.encode()
            result = inspect(manifest(f'{name}.svg', 'added', True), registry, BASE_REGISTRY)
            self.assertEqual(result['checks'][0]['name_rule']['status'], 'fail', name)
            self.assertEqual(result['checks'][0]['registry_entry']['status'], 'pass', name)
            self.assertEqual(result['result'], 'FAIL', name)

    def test_modified_existing_underscore_name_keeps_its_name(self):
        check = inspect(manifest('apple_pay.svg'), BASE_REGISTRY, BASE_REGISTRY)['checks'][0]
        self.assertEqual(check['icon'], 'existing')
        self.assertEqual(check['name_rule']['status'], 'pass')
        self.assertEqual(check['result'], 'PASS')

    def test_rename_of_existing_icon_fails(self):
        registry = BASE_REGISTRY.replace(b'apple_pay', b'applepay')
        data = manifest('applepay.svg', 'renamed', True, ['netsqr.svg', 'applepay.svg'], ICONS + 'apple_pay.svg')
        result = inspect(data, registry, BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['existing_name_preserved']['status'], 'fail')
        self.assertTrue(any(check['check'] == 'existing_entry_kept' and check['status'] == 'fail' for check in result['registry_checks']))
        self.assertEqual(result['result'], 'FAIL')

    def test_new_svg_without_registry_change_fails(self):
        result = inspect(manifest('newpay.svg', 'added'), BASE_REGISTRY, BASE_REGISTRY)
        check = result['checks'][0]
        self.assertEqual(check['registry_entry']['status'], 'fail')
        self.assertEqual(check['result'], 'FAIL')
        self.assertEqual(result['result'], 'FAIL')

    def test_uppercase_extension_is_downloaded_and_fails(self):
        data, payloads = collect(PR_URL, fake_api(filename='netsqr.SVG'))
        self.assertEqual(len(data['svg_files']), 1)
        registry = data['payment_icons_registry']
        result = inspect(data, payloads[registry['head']['local_path']], payloads[registry['base']['local_path']])
        self.assertEqual(result['checks'][0]['extension']['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def test_name_comparison_is_case_sensitive(self):
        registry = BASE_REGISTRY.replace(b'netsqr', b'NetsQR')
        check = inspect(manifest(registry_changed=True), registry, BASE_REGISTRY)['checks'][0]['registry_entry']
        self.assertEqual(check['status'], 'fail')
        self.assertEqual(check['case_insensitive_candidates'], ['NetsQR'])

    def test_label_does_not_substitute_for_name(self):
        registry = b'- name: another\n  label: netsqr\n  group: other\n- name: apple_pay\n  label: Apple Pay\n  group: wallets\n'
        result = inspect(manifest(registry_changed=True), registry, BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_icon_only_update_needs_no_yaml_change(self):
        data, payloads = collect(PR_URL, fake_api(registry=False))
        registry = data['payment_icons_registry']
        self.assertFalse(registry['changed'])
        result = inspect(data, payloads[registry['head']['local_path']], payloads[registry['base']['local_path']])
        self.assertEqual(result['checks'][0]['result'], 'PASS')
        self.assertEqual(result['registry_checks'], [])
        self.assertEqual(result['result'], 'PASS')

    def test_duplicate_names_fail(self):
        result = inspect(manifest(registry_changed=True), BASE_REGISTRY + b'- name: netsqr\n  label: NETS QR\n  group: other\n', BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['registry_entry']['exact_matches'], 2)
        self.assertEqual(result['result'], 'FAIL')

    def test_duplicate_yaml_keys_fail(self):
        result = inspect(manifest(registry_changed=True), b'- name: wrong\n  name: netsqr\n', BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_malformed_yaml_fails_instead_of_skipping(self):
        result = inspect(manifest(registry_changed=True), b'- name: [', BASE_REGISTRY)
        self.assertEqual(result['checks'][0]['registry_entry']['status'], 'fail')

    def test_malformed_yaml_in_registry_only_change_fails(self):
        data = manifest(registry_changed=True)
        data['svg_files'] = []
        result = inspect(data, b'- name: [', BASE_REGISTRY)
        self.assertEqual(result['checks'], [])
        self.assertEqual(result['registry_checks'][0]['check'], 'registry_parse')
        self.assertEqual(result['result'], 'FAIL')

    def test_registry_entry_without_svg_fails(self):
        data = manifest(registry_changed=True)
        data['svg_files'] = []
        result = inspect(data, BASE_REGISTRY + b'- name: ghostpay\n  label: Ghost Pay\n  group: wallets\n', BASE_REGISTRY)
        entry = next(check for check in result['registry_checks'] if check.get('name') == 'ghostpay')
        self.assertEqual(entry['status'], 'fail')
        self.assertIn('No SVG file', entry['reasons'][0])
        self.assertEqual(result['result'], 'FAIL')

    def test_deleted_svg_with_retained_entry_fails(self):
        data = manifest()
        data['svg_files'] = []
        data['deleted_svg_files'] = [ICONS + 'netsqr.svg']
        data['head_icon_files'] = [ICONS + 'apple_pay.svg']
        result = inspect(data, BASE_REGISTRY, BASE_REGISTRY)
        entry = next(check for check in result['registry_checks'] if check.get('name') == 'netsqr')
        self.assertEqual(entry['check'], 'retained_entry_svg')
        self.assertEqual(entry['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def label_change(self, svg_sources):
        data = manifest(registry_changed=True)
        data['svg_files'] = []
        head = BASE_REGISTRY.replace(b'label: NETS QR', b'label: NETS QR New')
        result = inspect(data, head, BASE_REGISTRY, svg_sources)
        return result, next(check for check in result['registry_checks'] if check['check'] == 'label_title')

    def test_label_change_with_mismatched_title_fails(self):
        result, check = self.label_change({ICONS + 'netsqr.svg': TITLED_SVG % b'NETS QR'})
        self.assertEqual(check['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def test_label_change_with_matching_title_passes(self):
        result, check = self.label_change({ICONS + 'netsqr.svg': TITLED_SVG % b'NETS QR New'})
        self.assertEqual(check['status'], 'pass')
        self.assertEqual(result['result'], 'PASS')

    def test_label_change_without_svg_bytes_is_incomplete(self):
        result, check = self.label_change(None)
        self.assertEqual(check['status'], 'not_checked')
        self.assertEqual(result['result'], 'INCOMPLETE')

    def test_pr_label_change_collects_unchanged_svg(self):
        head = BASE_REGISTRY.replace(b'label: NETS QR', b'label: NETS QR New')
        for title, expected in ((b'NETS QR', 'FAIL'), (b'NETS QR New', 'PASS')):
            with self.subTest(title=title):
                data, payloads = collect(PR_URL, fake_api(head_registry=head, svg_changed=False, svg=TITLED_SVG % title))
                self.assertEqual(data['svg_files'], [])
                self.assertEqual([record['path'] for record in data['label_svg_files']], [ICONS + 'netsqr.svg'])
                registry = data['payment_icons_registry']
                sources = {record['path']: payloads[record['local_path']] for record in data['label_svg_files']}
                result = inspect(data, payloads[registry['head']['local_path']], payloads[registry['base']['local_path']], sources)
                self.assertEqual(result['result'], expected)

    def test_pr_label_change_without_pyyaml_is_incomplete(self):
        head = BASE_REGISTRY.replace(b'label: NETS QR', b'label: NETS QR New')
        with mock.patch('fetch_pr_svgs.label_changed_names', side_effect=ImportError('yaml')):
            data, payloads = collect(PR_URL, fake_api(head_registry=head, svg_changed=False, svg=TITLED_SVG % b'NETS QR New'))
        self.assertIsNone(data['label_svg_files'])
        registry = data['payment_icons_registry']
        result = inspect(data, payloads[registry['head']['local_path']], payloads[registry['base']['local_path']], {})
        self.assertEqual(result['result'], 'INCOMPLETE')

    def test_changed_entry_with_invalid_group_fails(self):
        data = manifest(registry_changed=True)
        data['svg_files'] = []
        result = inspect(data, BASE_REGISTRY.replace(b'group: other', b'group: misc'), BASE_REGISTRY)
        entry = next(check for check in result['registry_checks'] if check.get('name') == 'netsqr')
        self.assertEqual(entry['entry'], 'changed')
        self.assertEqual(entry['status'], 'fail')

    def test_removed_registry_fails(self):
        data = manifest(registry_changed=True)
        data['payment_icons_registry'].update({'status': 'removed', 'head': None})
        self.assertEqual(inspect(data, None, BASE_REGISTRY)['result'], 'FAIL')

    def test_missing_registry_bytes_are_not_an_unchanged_registry(self):
        with self.assertRaises(ValueError):
            inspect(manifest())

    def test_old_manifest_requires_refresh(self):
        data = manifest()
        del data['payment_icons_registry']['head']
        with self.assertRaises(ValueError):
            inspect(data, BASE_REGISTRY, BASE_REGISTRY)

    def test_registry_download_preserves_crlf_bytes(self):
        data, payloads = collect(PR_URL, fake_api())
        registry = data['payment_icons_registry']
        self.assertTrue(registry['changed'])
        self.assertEqual(payloads[registry['head']['local_path']], BASE_REGISTRY.replace(b'\n', b'\r\n'))
        self.assertEqual(payloads[registry['base']['local_path']], BASE_REGISTRY)

    def test_corrupt_registry_blob_is_rejected(self):
        with self.assertRaises(ValueError):
            collect(PR_URL, fake_api(corrupt_registry=True))

    def test_moving_head_is_rejected(self):
        with self.assertRaises(ValueError):
            collect(PR_URL, fake_api(moving_head=True))


class LocalChangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='svg-local-test-')
        self.addCleanup(self.temp.cleanup)
        self.clone = Path(self.temp.name)
        self.git('init', '-q', '-b', 'master')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        (self.clone / ICONS).mkdir(parents=True)
        (self.clone / 'db').mkdir()
        (self.clone / ICONS / 'netsqr.svg').write_bytes(b'<svg/>\n')
        (self.clone / ICONS / 'apple_pay.svg').write_bytes(b'<svg/>\n')
        (self.clone / 'db/payment_icons.yml').write_bytes(BASE_REGISTRY)
        self.git('add', '.')
        self.git('commit', '-q', '-m', 'base')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.clone), *args], check=True, capture_output=True)

    def run_local(self):
        data, payloads = collect_local(self.clone, 'master')
        registry = data['payment_icons_registry']
        sources = {record['path']: payloads[record['local_path']] for record in data['svg_files'] + data['label_svg_files']}
        return data, inspect(data, payloads[registry['head']['local_path']], payloads[registry['base']['local_path']], sources)

    def test_untracked_new_icon_with_entry_passes(self):
        (self.clone / ICONS / 'newpay.svg').write_bytes(b'<svg/>')
        with open(self.clone / 'db/payment_icons.yml', 'ab') as registry:
            registry.write(b'- name: newpay\n  label: NewPay\n  group: wallets\n')
        data, result = self.run_local()
        self.assertEqual([(entry['path'], entry['status']) for entry in data['svg_files']], [(ICONS + 'newpay.svg', 'added')])
        self.assertTrue(data['payment_icons_registry']['changed'])
        self.assertEqual(result['result'], 'PASS')

    def test_untracked_new_icon_without_entry_fails(self):
        (self.clone / ICONS / 'newpay.svg').write_bytes(b'<svg/>')
        _, result = self.run_local()
        self.assertEqual(result['checks'][0]['registry_entry']['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def test_modified_existing_underscore_icon_passes(self):
        (self.clone / ICONS / 'apple_pay.svg').write_bytes(b'<svg role="img"/>')
        data, result = self.run_local()
        self.assertEqual(data['svg_files'][0]['status'], 'modified')
        self.assertEqual(result['result'], 'PASS')

    def test_deleted_icon_with_retained_entry_fails(self):
        (self.clone / ICONS / 'netsqr.svg').unlink()
        data, result = self.run_local()
        self.assertEqual(data['deleted_svg_files'], [ICONS + 'netsqr.svg'])
        self.assertEqual(result['checks'], [])
        entry = next(check for check in result['registry_checks'] if check.get('name') == 'netsqr')
        self.assertEqual(entry['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')

    def test_label_change_checks_unchanged_svg_title(self):
        for title, expected in ((b'NETS QR', 'FAIL'), (b'NETS QR New', 'PASS')):
            with self.subTest(title=title):
                (self.clone / ICONS / 'netsqr.svg').write_bytes(TITLED_SVG % title)
                self.git('commit', '-q', '-am', 'title')
                (self.clone / 'db/payment_icons.yml').write_bytes(BASE_REGISTRY.replace(b'label: NETS QR', b'label: NETS QR New'))
                data, result = self.run_local()
                self.assertEqual(data['svg_files'], [])
                self.assertEqual([record['path'] for record in data['label_svg_files']], [ICONS + 'netsqr.svg'])
                check = next(check for check in result['registry_checks'] if check['check'] == 'label_title')
                self.assertEqual(check['status'], 'pass' if expected == 'PASS' else 'fail')
                self.assertEqual(result['result'], expected)
                self.git('checkout', '-q', '--', 'db/payment_icons.yml')

    def test_committed_rename_of_existing_icon_fails(self):
        self.git('checkout', '-q', '-b', 'work')
        self.git('mv', ICONS + 'apple_pay.svg', ICONS + 'applepay.svg')
        self.git('commit', '-q', '-m', 'rename')
        data, result = self.run_local()
        self.assertEqual(data['svg_files'][0]['status'], 'renamed')
        self.assertEqual(result['checks'][0]['existing_name_preserved']['status'], 'fail')
        self.assertEqual(result['result'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
