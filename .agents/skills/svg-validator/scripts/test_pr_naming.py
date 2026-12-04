#!/usr/bin/env python3
"""Regression cases for original PR filenames and the conditional YAML cross-check."""

import base64
import hashlib
import unittest

from fetch_pr_svgs import collect
from inspect_pr_naming import inspect


HEAD = 'a' * 40
PR_URL = 'https://github.com/example/payment_icons/pull/1'


def manifest(filename='netsqr.svg', registry_changed=True):
    return {
        'head_sha': HEAD,
        'svg_files': [{'path': 'app/assets/images/payment_icons/' + filename, 'status': 'modified'}],
        'payment_icons_registry': {'path': 'db/payment_icons.yml', 'changed': registry_changed, 'status': 'modified'},
    }


def fake_api(registry=True, filename='netsqr.svg', corrupt_registry=False, moving_head=False):
    contents = [('app/assets/images/payment_icons/' + filename, b'<svg/>\n')]
    if registry:
        contents.append(('db/payment_icons.yml', b'- name: netsqr\r\n  label: NETS QR\r\n'))
    files, blobs = [], {}
    for path, raw in contents:
        sha = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        files.append({'filename': path, 'status': 'modified', 'sha': sha})
        blobs[sha] = {'encoding': 'base64', 'sha': sha, 'size': len(raw), 'content': base64.b64encode(raw).decode()}
        if corrupt_registry and path.endswith('.yml'):
            blobs[sha]['content'] = base64.b64encode(b'changed').decode()
    pr_calls = 0

    def api(endpoint, paginate=False):
        nonlocal pr_calls
        if '/files?' in endpoint:
            return [files]
        if '/git/blobs/' in endpoint:
            return blobs[endpoint.rsplit('/', 1)[-1]]
        pr_calls += 1
        return {'head': {'sha': 'b' * 40 if moving_head and pr_calls > 1 else HEAD}, 'changed_files': len(files), 'title': 'Icon update'}

    return api


class NamingTests(unittest.TestCase):
    def test_matching_name_ignores_human_label(self):
        result = inspect(manifest(), b'- name: netsqr\n  label: NETS QR\n')
        self.assertEqual(result['checks'][0]['result'], 'PASS')

    def test_uppercase_original_basename_fails(self):
        result = inspect(manifest('NetsQR.svg'), b'- name: NetsQR\n')
        self.assertEqual(result['checks'][0]['lowercase_filename']['status'], 'fail')

    def test_underscore_fails_even_with_matching_registry_name(self):
        data = manifest('amazon_pay.svg')
        data['svg_files'][0]['status'] = 'added'
        check = inspect(data, b'- name: amazon_pay\n  label: Amazon Pay\n')['checks'][0]
        self.assertEqual(check['yaml_name_match']['status'], 'pass')
        self.assertEqual(check['underscore_free_filename']['status'], 'fail')
        self.assertEqual(check['result'], 'FAIL')

    def test_underscore_fails_without_registry_change(self):
        check = inspect(manifest('amazon_pay.svg', registry_changed=False))['checks'][0]
        self.assertEqual(check['yaml_name_match']['status'], 'not_applicable')
        self.assertEqual(check['underscore_free_filename']['status'], 'fail')
        self.assertEqual(check['result'], 'FAIL')

    def test_uppercase_extension_is_downloaded_and_fails(self):
        data, payloads = collect(PR_URL, fake_api(filename='netsqr.SVG'))
        self.assertEqual(len(data['svg_files']), 1)
        result = inspect(data, payloads[data['payment_icons_registry']['local_path']])
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_name_comparison_is_case_sensitive(self):
        result = inspect(manifest(), b'- name: NetsQR\n')
        check = result['checks'][0]['yaml_name_match']
        self.assertEqual(check['status'], 'fail')
        self.assertEqual(check['case_insensitive_candidates'], ['NetsQR'])

    def test_label_does_not_substitute_for_name(self):
        result = inspect(manifest(), b'- name: another_icon\n  label: netsqr\n')
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_icon_only_update_needs_no_yaml_change(self):
        data, payloads = collect(PR_URL, fake_api(registry=False))
        result = inspect(data)
        self.assertEqual(len(payloads), 1)
        self.assertEqual(result['checks'][0]['result'], 'PASS')
        self.assertEqual(result['checks'][0]['yaml_name_match']['status'], 'not_applicable')

    def test_unchanged_entry_can_match_in_modified_registry(self):
        result = inspect(manifest(), b'- name: netsqr\n- name: another_icon\n')
        self.assertEqual(result['checks'][0]['result'], 'PASS')

    def test_duplicate_names_fail(self):
        result = inspect(manifest(), b'- name: netsqr\n- name: netsqr\n')
        self.assertEqual(result['checks'][0]['yaml_name_match']['exact_matches'], 2)
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_duplicate_yaml_keys_fail(self):
        result = inspect(manifest(), b'- name: wrong\n  name: netsqr\n')
        self.assertEqual(result['checks'][0]['result'], 'FAIL')

    def test_malformed_yaml_fails_instead_of_skipping(self):
        result = inspect(manifest(), b'- name: [')
        self.assertEqual(result['checks'][0]['yaml_name_match']['status'], 'fail')

    def test_removed_registry_fails(self):
        data = manifest()
        data['payment_icons_registry']['status'] = 'removed'
        self.assertEqual(inspect(data)['checks'][0]['result'], 'FAIL')

    def test_missing_registry_evidence_is_not_an_icon_only_update(self):
        with self.assertRaises(ValueError):
            inspect(manifest())

    def test_old_manifest_requires_refresh(self):
        data = manifest()
        del data['payment_icons_registry']
        with self.assertRaises(ValueError):
            inspect(data)

    def test_registry_download_preserves_crlf_bytes(self):
        data, payloads = collect(PR_URL, fake_api())
        registry = data['payment_icons_registry']
        self.assertTrue(registry['changed'])
        self.assertEqual(payloads[registry['local_path']], b'- name: netsqr\r\n  label: NETS QR\r\n')

    def test_corrupt_registry_blob_is_rejected(self):
        with self.assertRaises(ValueError):
            collect(PR_URL, fake_api(corrupt_registry=True))

    def test_moving_head_is_rejected(self):
        with self.assertRaises(ValueError):
            collect(PR_URL, fake_api(moving_head=True))


if __name__ == '__main__':
    unittest.main()
