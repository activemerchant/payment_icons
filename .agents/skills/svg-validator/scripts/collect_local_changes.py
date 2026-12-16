#!/usr/bin/env python3
"""Build the PR-style manifest from a local clone, before a PR exists.

The manifest compares the working tree, including uncommitted and untracked files, with the merge
base of HEAD and the base branch. Its format is the one fetch_pr_svgs.py writes, so the same checks
run on it.
"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess

from fetch_pr_svgs import ICONS_DIRECTORY, REGISTRY_PATH, git_blob_sha, label_changed_names, label_svg_record, save


def git(clone, *args, raw=False):
    result = subprocess.run(['git', '-C', str(clone), *args], check=True, capture_output=True, timeout=120)
    return result.stdout if raw else result.stdout.decode()


def changed_paths(clone, merge_base):
    """Return (status, path, previous path) for each change since the merge base."""
    output = git(clone, 'diff', '--name-status', '-z', '-M', merge_base, '--')
    fields = output.split('\0')
    changes, index = [], 0
    while index < len(fields) and fields[index]:
        code = fields[index]
        if code.startswith('R'):
            changes.append(('renamed', fields[index + 2], fields[index + 1]))
            index += 3
            continue
        status = {'A': 'added', 'M': 'modified', 'D': 'removed', 'T': 'modified'}.get(code[0], 'modified')
        changes.append((status, fields[index + 1], None))
        index += 2
    untracked = git(clone, 'ls-files', '--others', '--exclude-standard', '-z').split('\0')
    known = {path for _, path, _ in changes}
    changes += [('added', path, None) for path in untracked if path and path not in known]
    return changes


def collect(clone, base='origin/master'):
    clone = Path(clone).resolve()
    head = git(clone, 'rev-parse', 'HEAD').strip()
    merge_base = git(clone, 'merge-base', 'HEAD', base).strip()
    entries, deleted, payloads = [], [], {}
    registry = {'changed': False, 'path': REGISTRY_PATH}
    for status, filename, previous in changed_paths(clone, merge_base):
        path = PurePosixPath(filename)
        is_svg = path.suffix.lower() == '.svg'
        is_registry = REGISTRY_PATH in (filename, previous)
        if not is_svg and not is_registry:
            continue
        if status == 'removed':
            if is_svg:
                deleted.append(filename)
            if is_registry:
                registry = {'changed': True, 'path': filename, 'status': 'removed'}
            continue
        if is_registry:
            registry = {'changed': True, 'path': filename, 'status': status}
            if not is_svg:
                continue
        raw = (clone / filename).read_bytes()
        local_path = 'sources/' + filename
        payloads[local_path] = raw
        entries.append({'path': filename, 'status': status, 'previous_filename': previous, 'blob_sha': git_blob_sha(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw), 'local_path': local_path, 'source_url': None})
    head_file = clone / REGISTRY_PATH
    if head_file.is_file():
        raw = head_file.read_bytes()
        payloads['registry/head/' + REGISTRY_PATH] = raw
        registry['head'] = {'commit': 'working-tree', 'blob_sha': git_blob_sha(raw), 'size_bytes': len(raw), 'local_path': 'registry/head/' + REGISTRY_PATH}
    else:
        registry['head'] = None
    try:
        raw = git(clone, 'show', f'{merge_base}:{REGISTRY_PATH}', raw=True)
    except subprocess.CalledProcessError:
        registry['base'] = None
    else:
        payloads['registry/base/' + REGISTRY_PATH] = raw
        registry['base'] = {'commit': merge_base, 'blob_sha': git_blob_sha(raw), 'size_bytes': len(raw), 'local_path': 'registry/base/' + REGISTRY_PATH}
    # A label change must match the SVG title, also when the SVG itself is unchanged.
    label_svgs = []
    if registry['head'] is not None and registry['base'] is not None and registry['head']['blob_sha'] != registry['base']['blob_sha']:
        in_diff = {entry['path'] for entry in entries}
        try:
            names = label_changed_names(payloads[registry['head']['local_path']], payloads[registry['base']['local_path']])
        except ImportError:
            # Without PyYAML the label SVGs are unknown; inspect_pr_naming.py reports the label check as not_checked.
            names, label_svgs = [], None
        for name in names:
            path = ICONS_DIRECTORY + name + '.svg'
            if path in in_diff or not (clone / path).is_file():
                continue
            raw = (clone / path).read_bytes()
            local_path, record = label_svg_record(path, raw, 'working-tree')
            payloads[local_path] = raw
            label_svgs.append(record)
    icons = clone / ICONS_DIRECTORY
    head_icons = sorted(ICONS_DIRECTORY + item.name for item in icons.iterdir() if item.is_file()) if icons.is_dir() else []
    base_icons = sorted(line for line in git(clone, 'ls-tree', '-r', '--name-only', merge_base, '--', ICONS_DIRECTORY).splitlines() if line)
    manifest = {
        'source': 'local', 'clone': str(clone), 'head_sha': head, 'merge_base_sha': merge_base, 'base_ref': base,
        'svg_files': entries, 'deleted_svg_files': deleted, 'payment_icons_registry': registry,
        'label_svg_files': label_svgs,
        'head_icon_files': head_icons, 'base_icon_files': base_icons,
    }
    return manifest, payloads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clone', default='.', help='The local clone of payment_icons (default: the current directory).')
    parser.add_argument('--base', default='origin/master', help='The base branch to compare with (default: origin/master).')
    parser.add_argument('--output', required=True, help='A new directory for the copied source files and manifest.')
    args = parser.parse_args()
    manifest, payloads = collect(args.clone, args.base)
    save(args.output, manifest, payloads)
    print(json.dumps({'output': str(Path(args.output).resolve()), 'head_sha': manifest['head_sha'], 'merge_base_sha': manifest['merge_base_sha'], 'svg_files': [{'path': item['path'], 'status': item['status'], 'size_bytes': item['size_bytes']} for item in manifest['svg_files']], 'deleted_svg_files': manifest['deleted_svg_files'], 'registry_changed': manifest['payment_icons_registry']['changed']}, indent=2))


if __name__ == '__main__':
    main()
