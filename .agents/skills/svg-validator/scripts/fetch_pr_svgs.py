#!/usr/bin/env python3
"""Download changed SVGs and the payment icon registry from one stable PR revision."""

import argparse
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from urllib.parse import quote, urlparse


REGISTRY_PATH = 'db/payment_icons.yml'
ICONS_DIRECTORY = 'app/assets/images/payment_icons/'


def parse_pr_url(url):
    parsed = urlparse(url)
    match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)(?:/[^?]*)?', parsed.path)
    if parsed.scheme != 'https' or parsed.netloc != 'github.com' or not match:
        raise ValueError('Provide an https://github.com/OWNER/REPO/pull/NUMBER URL.')
    owner, repo, number = match.groups()
    return f'{owner}/{repo}', int(number)


def gh_json(endpoint, paginate=False):
    args = ['gh', 'api', endpoint]
    if paginate:
        args += ['--paginate', '--slurp']
    result = subprocess.run(args, check=True, capture_output=True, timeout=120)
    return json.loads(result.stdout)


def git_blob_sha(raw):
    return hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()


def decode_blob(blob, expected_sha):
    if blob.get('encoding') != 'base64':
        raise ValueError('Expected a base64 Git blob response.')
    raw = base64.b64decode(''.join(blob['content'].split()), validate=True)
    if len(raw) != blob['size'] or git_blob_sha(raw) != expected_sha or blob['sha'] != expected_sha:
        raise ValueError('Blob size or Git object hash does not match; do not validate this download.')
    return raw


def check_sha(sha):
    if not re.fullmatch(r'[a-f0-9]{40}', sha or ''):
        raise ValueError('Unexpected Git object hash.')
    return sha


def tree_files(api, repo, commit):
    """Map each file path to its blob hash in one commit."""
    tree = api(f'repos/{repo}/git/trees/{commit}?recursive=1')
    if tree.get('truncated'):
        raise ValueError('The repository tree listing is truncated. Use a local checkout instead.')
    return {item['path']: item['sha'] for item in tree['tree'] if item.get('type') == 'blob'}


def registry_record(api, repo, files, commit, local_path, payloads):
    """Download the registry at one commit, or return None when the commit has none."""
    sha = files.get(REGISTRY_PATH)
    if sha is None:
        return None
    raw = decode_blob(api(f'repos/{repo}/git/blobs/{check_sha(sha)}'), sha)
    payloads[local_path] = raw
    return {'commit': commit, 'blob_sha': sha, 'size_bytes': len(raw), 'local_path': local_path}


def label_changed_names(head_raw, base_raw):
    """Names of existing registry entries whose label differs between the merge base and the head.

    Unparseable registries give no names here; inspect_pr_naming.py reports the parse failure.
    """
    import yaml

    def labels(raw):
        records = yaml.safe_load(raw) if raw is not None else None
        if not isinstance(records, list):
            raise ValueError('not a list')
        return {record['name']: record.get('label') for record in records if isinstance(record, dict) and isinstance(record.get('name'), str)}

    try:
        head, base = labels(head_raw), labels(base_raw)
    except (yaml.YAMLError, ValueError, UnicodeError):
        return []
    return sorted(name for name in head if name in base and head[name] != base[name])


def label_svg_record(path, raw, commit):
    local_path = 'labels/' + path
    return local_path, {'path': path, 'commit': commit, 'blob_sha': git_blob_sha(raw), 'size_bytes': len(raw), 'local_path': local_path}


def collect(url, api=gh_json):
    repo, number = parse_pr_url(url)
    endpoint = f'repos/{repo}/pulls/{number}'
    pr = api(endpoint)
    head = check_sha(pr['head']['sha'])
    merge_base = check_sha(api(f'repos/{repo}/compare/{pr["base"]["sha"]}...{head}')['merge_base_commit']['sha'])
    files = [item for page in api(endpoint + '/files?per_page=100', paginate=True) for item in page]
    if len(files) != pr['changed_files']:
        raise ValueError('Changed-file listing is incomplete or changed during retrieval. Retry or use a local checkout.')
    entries, deleted, payloads = [], [], {}
    registry = {'changed': False, 'path': REGISTRY_PATH}
    for item in files:
        filename = item['filename']
        path = PurePosixPath(filename)
        is_svg = path.suffix.lower() == '.svg'
        is_registry = filename == REGISTRY_PATH or item.get('previous_filename') == REGISTRY_PATH
        if not is_svg and not is_registry:
            continue
        if path.is_absolute() or '..' in path.parts or '\\' in filename:
            raise ValueError('Unexpected repository path.')
        if item['status'] == 'removed':
            if is_svg:
                deleted.append(filename)
            if is_registry:
                registry = {'changed': True, 'path': filename, 'status': 'removed'}
            continue
        if is_registry:
            registry = {'changed': True, 'path': filename, 'status': item['status']}
            if not is_svg:
                continue
        sha = check_sha(item['sha'])
        raw = decode_blob(api(f'repos/{repo}/git/blobs/{sha}'), sha)
        local_path = 'sources/' + filename
        if local_path in payloads:
            raise ValueError('Duplicate changed-file path.')
        payloads[local_path] = raw
        entries.append({'path': filename, 'status': item['status'], 'previous_filename': item.get('previous_filename'), 'blob_sha': sha, 'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw), 'local_path': local_path, 'source_url': f'https://github.com/{repo}/blob/{head}/{quote(filename, safe="/")}'})
    head_files = tree_files(api, repo, head)
    base_files = tree_files(api, repo, merge_base)
    registry['head'] = registry_record(api, repo, head_files, head, 'registry/head/' + REGISTRY_PATH, payloads)
    registry['base'] = registry_record(api, repo, base_files, merge_base, 'registry/base/' + REGISTRY_PATH, payloads)
    if registry['head'] is not None:
        registry['source_url'] = f'https://github.com/{repo}/blob/{head}/{REGISTRY_PATH}'
    # A label change must match the SVG title, also when the SVG itself is not in the PR.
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
            if path in in_diff or path not in head_files:
                continue
            sha = check_sha(head_files[path])
            raw = decode_blob(api(f'repos/{repo}/git/blobs/{sha}'), sha)
            local_path, record = label_svg_record(path, raw, head)
            payloads[local_path] = raw
            label_svgs.append(record)
    if api(endpoint)['head']['sha'] != head:
        raise ValueError('PR head changed during retrieval. Retry before issuing a report.')
    manifest = {
        'source': 'pull_request', 'pr_url': f'https://github.com/{repo}/pull/{number}', 'repository': repo, 'number': number,
        'head_sha': head, 'merge_base_sha': merge_base, 'title': pr['title'], 'body': pr.get('body'), 'changed_files': len(files),
        'svg_files': entries, 'deleted_svg_files': deleted, 'payment_icons_registry': registry,
        'label_svg_files': label_svgs,
        'head_icon_files': sorted(path for path in head_files if path.startswith(ICONS_DIRECTORY)),
        'base_icon_files': sorted(path for path in base_files if path.startswith(ICONS_DIRECTORY)),
    }
    return manifest, payloads


def save(output, manifest, payloads):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    for local_path, raw in payloads.items():
        destination = output / local_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        if destination.read_bytes() != raw:
            raise OSError('Downloaded file did not survive the disk write unchanged.')
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pr_url')
    parser.add_argument('--output', required=True, help='A new directory for the preserved source files and manifest.')
    args = parser.parse_args()
    manifest, payloads = collect(args.pr_url)
    save(args.output, manifest, payloads)
    print(json.dumps({'output': str(Path(args.output).resolve()), 'head_sha': manifest['head_sha'], 'svg_files': [{'path': item['path'], 'size_bytes': item['size_bytes']} for item in manifest['svg_files']], 'deleted_svg_files': manifest['deleted_svg_files'], 'registry_changed': manifest['payment_icons_registry']['changed']}, indent=2))


if __name__ == '__main__':
    main()
