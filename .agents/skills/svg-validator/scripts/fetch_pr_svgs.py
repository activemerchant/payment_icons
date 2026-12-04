#!/usr/bin/env python3
"""Download changed SVGs and their changed YAML registry from one stable PR revision."""

import argparse
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from urllib.parse import quote, urlparse


REGISTRY_PATH = 'db/payment_icons.yml'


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


def decode_blob(blob, expected_sha):
    if blob.get('encoding') != 'base64':
        raise ValueError('Expected a base64 Git blob response.')
    raw = base64.b64decode(''.join(blob['content'].split()), validate=True)
    digest = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    if len(raw) != blob['size'] or digest != expected_sha or blob['sha'] != expected_sha:
        raise ValueError('Blob size or Git object hash does not match; do not validate this download.')
    return raw


def collect(url, api=gh_json):
    repo, number = parse_pr_url(url)
    endpoint = f'repos/{repo}/pulls/{number}'
    pr = api(endpoint)
    head = pr['head']['sha']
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
        sha = item['sha']
        if not re.fullmatch(r'[a-f0-9]{40}', sha):
            raise ValueError('Unexpected Git blob hash.')
        raw = decode_blob(api(f'repos/{repo}/git/blobs/{sha}'), sha)
        local_path = 'sources/' + filename
        if local_path in payloads:
            raise ValueError('Duplicate changed-file path.')
        payloads[local_path] = raw
        entry = {'path': filename, 'status': item['status'], 'previous_filename': item.get('previous_filename'), 'blob_sha': sha, 'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw), 'local_path': local_path, 'source_url': f'https://github.com/{repo}/blob/{head}/{quote(filename, safe="/")}' }
        if is_svg:
            entries.append(entry)
        if is_registry:
            registry = {'changed': True, **entry}
    if api(endpoint)['head']['sha'] != head:
        raise ValueError('PR head changed during retrieval. Retry before issuing a report.')
    manifest = {'pr_url': f'https://github.com/{repo}/pull/{number}', 'repository': repo, 'number': number, 'head_sha': head, 'title': pr['title'], 'body': pr.get('body'), 'changed_files': len(files), 'svg_files': entries, 'deleted_svg_files': deleted, 'payment_icons_registry': registry}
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
    print(json.dumps({'output': str(Path(args.output).resolve()), 'head_sha': manifest['head_sha'], 'svg_files': [{'path': item['path'], 'size_bytes': item['size_bytes']} for item in manifest['svg_files']], 'deleted_svg_files': manifest['deleted_svg_files']}, indent=2))


if __name__ == '__main__':
    main()
