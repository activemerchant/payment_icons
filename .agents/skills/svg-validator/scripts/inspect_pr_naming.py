#!/usr/bin/env python3
"""Check icon names, filenames and payment_icons.yml entries for a PR or local change.

The rules follow the repository's CI tests (test/unit/payment_icon_test.rb):
- A new icon name starts with a lowercase letter and has only lowercase letters and digits; a
  letter directly after a digit is uppercase (visa2Card). No underscores or hyphens.
- An existing icon keeps its name. A rename of an existing icon is a breaking change.
- Each submitted SVG has exactly one registry entry whose name is the filename without .svg.
- Each added or changed registry entry has an SVG, a label and a valid group.
- Each retained registry entry still has its SVG, so a deleted SVG fails.
- When an existing entry's label changes, its SVG title must equal the new label, also when the SVG
  is not in the change (test/unit/payment_icon_test.rb). Without the SVG bytes the check is not_checked.
"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import xml.etree.ElementTree as ET

import yaml

ICONS_DIRECTORY = 'app/assets/images/payment_icons'
NEW_NAME_PATTERN = re.compile(r'\A[a-z](?:(?![0-9][a-z])[a-z0-9]|(?<=[0-9])[A-Z])*\Z')
VALID_GROUPS = {'bank_transfers', 'convenience_stores', 'credit_cards', 'cryptocurrencies', 'other', 'wallets'}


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


def registry_records(raw):
    records = yaml.load(raw, Loader=UniqueSafeLoader)
    if not isinstance(records, list):
        raise ValueError('Expected a YAML list of payment icon entries.')
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get('name'), str):
            raise ValueError('Each payment icon entry must have a string name field.')
    return records


def parse_registry(raw):
    """Return (records, error)."""
    if raw is None:
        return [], None
    try:
        return registry_records(raw), None
    except (yaml.YAMLError, ValueError, UnicodeError) as error:
        return [], str(error)


def new_name_check(name):
    if NEW_NAME_PATTERN.match(name):
        return {'status': 'pass', 'rule': 'new'}
    return {'status': 'fail', 'rule': 'new', 'reason': f'New icon name {name} must start with a lowercase letter and contain only lowercase letters and digits, with a letter directly after a digit in uppercase (for example visa2Card). Underscores and hyphens are not allowed.'}


def svg_check(entry, head_names, base_names, base_icons, registry_error):
    path = PurePosixPath(entry['path'])
    stem = path.stem
    check = {'path': entry['path'], 'filename': path.name, 'status': entry['status']}
    in_directory = str(path.parent) == ICONS_DIRECTORY
    check['location'] = {'status': 'pass'} if in_directory else {'status': 'fail', 'reason': f'Icon SVGs belong in {ICONS_DIRECTORY}/.'}
    check['extension'] = {'status': 'pass'} if path.suffix == '.svg' else {'status': 'fail', 'reason': f'Use the lowercase .svg extension: rename {path.name} to {stem}.svg.'}
    existing = stem in base_names or str(path) in base_icons
    check['icon'] = 'existing' if existing else 'new'
    previous = entry.get('previous_filename')
    if entry['status'] == 'renamed' and previous:
        old = PurePosixPath(previous)
        if old.stem != stem and (old.stem in base_names or previous in base_icons):
            check['existing_name_preserved'] = {'status': 'fail', 'reason': f'The PR renames the existing icon {old.stem} to {stem}. The library builds asset paths from the name, so a rename breaks integrations. Keep {old.name} and update its artwork in place.'}
    if existing:
        check['name_rule'] = {'status': 'pass', 'rule': 'existing', 'reason': f'{stem} is an existing icon; it keeps its name.'}
    else:
        check['name_rule'] = new_name_check(stem)
    if registry_error:
        match = {'status': 'fail', 'reason': f'payment_icons.yml at the reviewed revision cannot be parsed: {registry_error}'}
    else:
        count = head_names[stem]
        match = {'status': 'pass' if count == 1 else 'fail', 'expected_name': stem, 'exact_matches': count}
        if count == 0:
            match['reason'] = f'No exact name: {stem} entry in payment_icons.yml at the reviewed revision. Add one, or rename the file to match its entry.'
            match['case_insensitive_candidates'] = sorted(name for name in head_names if name.casefold() == stem.casefold())
        elif count > 1:
            match['reason'] = f'Multiple name: {stem} entries make the registry mapping ambiguous.'
    check['registry_entry'] = match
    parts = [value for key, value in check.items() if isinstance(value, dict)]
    check['result'] = 'FAIL' if any(part['status'] == 'fail' for part in parts) else 'PASS'
    return check


def svg_title(raw):
    """Return the text of the first title element, or raise ValueError."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError(f'The SVG cannot be parsed: {error}')
    for element in root.iter():
        if element.tag.rsplit('}', 1)[-1] == 'title':
            return ''.join(element.itertext())
    raise ValueError('The SVG has no title element.')


def label_title_check(name, label, svg_sources):
    path = f'{ICONS_DIRECTORY}/{name}.svg'
    check = {'check': 'label_title', 'name': name, 'label': label}
    if svg_sources is None or path not in svg_sources:
        return dict(check, status='not_checked', reason=f'The label of {name} changes, but the bytes of {path} were not collected, so its title cannot be compared. Retrieve the change again with fetch_pr_svgs.py or collect_local_changes.py.')
    try:
        title = svg_title(svg_sources[path])
    except ValueError as error:
        return dict(check, status='fail', reason=f'{path}: {error}')
    check['title'] = title
    if title != label:
        return dict(check, status='fail', reason=f'The label of {name} is {label!r}, but the title in {path} is {title!r}. They must match exactly.')
    return dict(check, status='pass')


def registry_checks(registry, head_records, base_records, head_error, base_error, head_icon_stems, svg_sources=None):
    checks = []
    if registry.get('status') == 'removed' or registry.get('head') is None:
        return [{'check': 'registry_present', 'status': 'fail', 'reason': 'payment_icons.yml is missing at the reviewed revision.'}]
    if head_error:
        return [{'check': 'registry_parse', 'status': 'fail', 'reason': f'payment_icons.yml at the reviewed revision cannot be parsed: {head_error}'}]
    if base_error:
        checks.append({'check': 'base_registry_parse', 'status': 'not_checked', 'reason': f'payment_icons.yml at the merge base cannot be parsed, so new and changed entries cannot be told apart: {base_error}'})
    head_counts = Counter(record['name'] for record in head_records)
    for name, count in sorted(head_counts.items()):
        if count > 1:
            checks.append({'check': 'unique_name', 'name': name, 'status': 'fail', 'reason': f'payment_icons.yml has {count} entries with name: {name}.'})
    base_by_name = {record['name']: record for record in base_records}
    head_names = set(head_counts)
    for name in sorted(set(base_by_name) - head_names):
        checks.append({'check': 'existing_entry_kept', 'name': name, 'status': 'fail', 'reason': f'The change removes the existing entry name: {name}. Removing or renaming an existing icon breaks integrations.'})
    for record in head_records:
        name = record['name']
        if base_error or base_by_name.get(name) == record:
            if name not in head_icon_stems:
                checks.append({'check': 'retained_entry_svg', 'name': name, 'status': 'fail', 'reason': f'payment_icons.yml keeps name: {name}, but {ICONS_DIRECTORY}/{name}.svg does not exist at the reviewed revision. Restore the SVG; removing an existing icon breaks integrations.'})
            continue
        kind = 'changed' if name in base_by_name else 'added'
        problems = []
        if kind == 'added':
            rule = new_name_check(name)
            if rule['status'] == 'fail':
                problems.append(rule['reason'])
        if name not in head_icon_stems:
            problems.append(f'No SVG file {ICONS_DIRECTORY}/{name}.svg exists at the reviewed revision.')
        if not isinstance(record.get('label'), str) or not record['label'].strip():
            problems.append('The entry has no label.')
        if record.get('group') not in VALID_GROUPS:
            problems.append(f'The group {record.get("group")!r} is not one of: {", ".join(sorted(VALID_GROUPS))}.')
        check = {'check': 'registry_entry', 'name': name, 'entry': kind, 'status': 'fail' if problems else 'pass'}
        if problems:
            check['reasons'] = problems
        checks.append(check)
        if kind == 'changed' and name in head_icon_stems and record.get('label') != base_by_name[name].get('label') and isinstance(record.get('label'), str):
            checks.append(label_title_check(name, record['label'], svg_sources))
    return checks


def inspect(manifest, head_raw=None, base_raw=None, svg_sources=None):
    """svg_sources maps repository paths to the SVG bytes of svg_files and label_svg_files."""
    registry = manifest.get('payment_icons_registry')
    if registry is None or 'head' not in registry or 'head_icon_files' not in manifest:
        raise ValueError('Manifest predates registry checks. Retrieve it again with fetch_pr_svgs.py or collect_local_changes.py.')
    if registry['head'] is not None and head_raw is None:
        raise ValueError('The payment_icons.yml bytes at the reviewed revision are unavailable.')
    head_records, head_error = parse_registry(head_raw)
    base_records, base_error = parse_registry(base_raw)
    if registry['head'] is None and not head_error:
        head_error = 'payment_icons.yml is missing at the reviewed revision.'
    head_names = Counter(record['name'] for record in head_records)
    base_names = {record['name'] for record in base_records}
    base_icons = set(manifest.get('base_icon_files', []))
    head_icon_stems = {PurePosixPath(path).stem for path in manifest['head_icon_files'] if PurePosixPath(path).suffix == '.svg'}
    checks = [svg_check(entry, head_names, base_names, base_icons, head_error) for entry in manifest['svg_files']]
    registry_results = registry_checks(registry, head_records, base_records, head_error, base_error, head_icon_stems, svg_sources)
    failed = any(check['result'] == 'FAIL' for check in checks) or any(check['status'] == 'fail' for check in registry_results)
    incomplete = any(check['status'] == 'not_checked' for check in registry_results)
    return {
        'head_sha': manifest['head_sha'],
        'merge_base_sha': manifest.get('merge_base_sha'),
        'registry_changed': registry['changed'],
        'checks': checks,
        'registry_checks': registry_results,
        'result': 'FAIL' if failed else 'INCOMPLETE' if incomplete else 'PASS',
    }


def read_registry(download, record):
    if not record:
        return None
    raw = (download / record['local_path']).read_bytes()
    if len(raw) != record['size_bytes'] or hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() != record['blob_sha']:
        raise ValueError(f'Registry bytes at {record["local_path"]} no longer match the recorded Git blob.')
    return raw


def read_svg_sources(download, manifest):
    sources = {}
    for record in (manifest.get('svg_files') or []) + (manifest.get('label_svg_files') or []):
        raw = (download / record['local_path']).read_bytes()
        if len(raw) != record['size_bytes'] or hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() != record['blob_sha']:
            raise ValueError(f'SVG bytes at {record["local_path"]} no longer match the recorded Git blob.')
        sources[record['path']] = raw
    return sources


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('download', type=Path, help='Directory created by fetch_pr_svgs.py or collect_local_changes.py.')
    args = parser.parse_args()
    manifest = json.loads((args.download / 'manifest.json').read_text())
    registry = manifest.get('payment_icons_registry', {})
    result = inspect(manifest, read_registry(args.download, registry.get('head')), read_registry(args.download, registry.get('base')),
                     read_svg_sources(args.download, manifest))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
