"""Reconstruct the frozen W06 review source; never create a model permit or run tasks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import zipfile

from baseline_reader import baselines, members, apply_patch

FORMAT = 'w06-interaction-course-delta-review-1'
MANIFEST = 'artifacts/w06/assembly/manifest.json'
CANDIDATE = '7107c1fcff38937066c42a624ddd6013d4d063c9019734149f643129dc1a3296'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def require(ok, code):
    if not ok:
        raise ValueError(code)


def safe_path(name):
    require(isinstance(name, str) and name and not name.startswith('/'), 'UNSAFE_PATH')
    require(all(p not in ('', '.', '..') and ':' not in p and '\\' not in p and
                all(ord(c) >= 32 for c in p) for p in name.split('/')), 'UNSAFE_PATH')
    return name


def assemble(course, w05, release, expected, output):
    target = Path(output)
    require(not os.path.lexists(target), 'NEW_TARGET_REQUIRED')
    target = target.parent.resolve(strict=True) / target.name
    require(file_sha(release) == expected, 'RELEASE_SHA_MISMATCH')
    base, _ = baselines(Path(course), Path(w05))
    with zipfile.ZipFile(release) as z:
        entries = members(z)
        require(all(n.startswith(('customer/w06/', 'artifacts/w06/', 'docs/w06/'))
                    for n in entries), 'UNEXPECTED_PACKAGE_ROOT')
        manifest = json.loads(z.read(MANIFEST))
        require(manifest['format'] == FORMAT and manifest['candidate_sha256'] == CANDIDATE,
                'CANDIDATE_MISMATCH')
        table = manifest['package_files']
        require(set(entries) == set(table) | {MANIFEST}, 'PACKAGE_FILE_SET_MISMATCH')
        require(all(file_sha_value == sha(z.read(name)) for name, file_sha_value in table.items()),
                'PACKAGE_CONTENT_MISMATCH')
        targets = manifest['source_files']
        require(len(targets) == 408, 'SOURCE_FILE_COUNT_MISMATCH')
        require(set(manifest['changes']) <= set(targets), 'UNEXPECTED_CHANGE')
        rebuilt = {}
        for name, digest in targets.items():
            safe_path(name)
            old = base.get(name)
            change = manifest['changes'].get(name)
            if change:
                require(change['base_sha256'] == (sha(old) if old is not None else None),
                        'PATCH_BASE_MISMATCH:' + name)
                payload = z.read(change['payload'])
                if change['mode'] == 'copy':
                    raw = payload
                else:
                    require(change['mode'] == 'lines', 'PATCH_MODE_UNKNOWN')
                    raw = apply_patch(old, json.loads(payload))
            else:
                require(old is not None, 'BASE_FILE_MISSING:' + name)
                raw = old
            require(sha(raw) == digest, 'SOURCE_SHA_MISMATCH:' + name)
            rebuilt[name] = raw
        source = json.loads(rebuilt['source-manifest.json'])
        require(source['candidate_sha256'] == CANDIDATE and
                set(source['files']) | {'source-manifest.json', 'assembly-receipt.json'} == set(targets),
                'SOURCE_MANIFEST_MISMATCH')
        require(all(sha(rebuilt[n]) == h for n, h in source['files'].items()), 'SOURCE_MANIFEST_HASH')
        # No destination writes until all inputs, payloads and reconstructed bytes pass.
        target.mkdir(exist_ok=False)
        for name, raw in rebuilt.items():
            p = target / name
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open('xb') as f:
                f.write(raw)
    return {'candidate_sha256': CANDIDATE, 'source_files': len(source['files']),
            'total_files': len(rebuilt), 'target': str(target),
            'source_equivalence': True, 'release_sha256': expected,
            'runtime_executed': False, 'independent_acceptance': False,
            'note': 'Delivery docs remain beside this assembler. Reconstructed historical docs are retained for source identity.'}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('course', 'w05', 'release', 'expected-sha256', 'out'):
        p.add_argument('--' + arg, required=True)
    a = p.parse_args()
    print(json.dumps(assemble(a.course, a.w05, a.release, a.expected_sha256, a.out),
                     ensure_ascii=False, indent=2))
