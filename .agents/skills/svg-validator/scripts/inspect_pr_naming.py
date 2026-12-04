#!/usr/bin/env python3
"""Check lowercase SVG basenames without underscores and changed registry names."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath

import yaml

class UniqueSafeLoader(yaml.SafeLoader):
    """Reject ambiguous duplicate YAML keys without constructing arbitrary objects."""


def unique_mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise ValueError('Registry mapping keys must be strings.')
        if key in result:
            raise ValueError(f'Duplicate YAML key: {key}')
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def registry_names(raw):
    records = yaml.load(raw, Loader=UniqueSafeLoader)
    if not isinstance(records, list):
        raise ValueError('Expected a YAML list of payment icon entries.')
    names = []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get('name'), str):
            raise ValueError('Each payment icon entry must have a string name field.')
        names.append(record['name'])
    return Counter(names)


def inspect(manifest, registry_raw=None):
    registry = manifest.get('payment_icons_registry')
    if registry is None:
        raise ValueError('Manifest predates registry checks. Retrieve the PR again with fetch_pr_svgs.py.')
    names, registry_error = Counter(), None
    if registry['changed']:
        if registry.get('status') == 'removed':
            registry_error = 'The PR removes payment_icons.yml while submitting SVG icons.'
        elif registry_raw is None:
            raise ValueError('Changed payment_icons.yml bytes are unavailable.')
        else:
            try:
                names = registry_names(registry_raw)
            except (yaml.YAMLError, ValueError) as error:
                registry_error = str(error)
    checks = []
    for entry in manifest['svg_files']:
        path = PurePosixPath(entry['path'])
        lowercase = path.name == path.name.lower()
        underscore_free = '_' not in path.name
        underscore_check = {'status': 'pass' if underscore_free else 'fail'}
        if not underscore_free:
            underscore_check['reason'] = f'SVG filename {path.name} contains a forbidden underscore. Rename it without underscores and keep its registry name aligned.'
        match = {'status': 'not_applicable', 'reason': 'No payment_icons.yml change in this PR; no YAML change is required for an icon-only update.'}
        if registry['changed']:
            count = names[path.stem]
            match = {
                'status': 'pass' if not registry_error and count == 1 else 'fail',
                'expected_name': path.stem,
                'exact_matches': count,
            }
            if registry_error:
                match['reason'] = registry_error
            elif count == 0:
                match['reason'] = f'No exact name: {path.stem} entry in the submitted payment_icons.yml.'
                match['case_insensitive_candidates'] = [name for name in names if name.casefold() == path.stem.casefold()]
            elif count > 1:
                match['reason'] = f'Multiple name: {path.stem} entries make the registry mapping ambiguous.'
        checks.append({
            'path': entry['path'],
            'filename': path.name,
            'lowercase_filename': {'status': 'pass' if lowercase else 'fail', 'expected': path.name.lower()},
            'underscore_free_filename': underscore_check,
            'yaml_name_match': match,
            'result': 'PASS' if lowercase and underscore_free and match['status'] != 'fail' else 'FAIL',
        })
    return {'head_sha': manifest['head_sha'], 'registry_changed': registry['changed'], 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('download', type=Path, help='Directory created by fetch_pr_svgs.py.')
    args = parser.parse_args()
    manifest = json.loads((args.download / 'manifest.json').read_text())
    registry = manifest.get('payment_icons_registry', {})
    raw = None
    if registry.get('changed') and registry.get('status') != 'removed':
        raw = (args.download / registry['local_path']).read_bytes()
        digest = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if len(raw) != registry['size_bytes'] or digest != registry['blob_sha']:
            raise ValueError('Registry bytes no longer match the downloaded Git blob.')
    print(json.dumps(inspect(manifest, raw), indent=2))


if __name__ == '__main__':
    main()
