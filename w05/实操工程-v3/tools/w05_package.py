"""Validate/copy the explicit native W05 runtime dependencies before packaging.

This supplements the normal platform/customer/product trees. It does not rebuild
metrics with an LLM or alter business inputs, prepared state, or old ZIP files.
"""
from pathlib import Path
import hashlib
import json
import shutil

REQUIRED = (
    'requirements-w05.lock.txt',
    'tools/w05.py', 'tools/w05_check.py', 'tools/w05_deepseek.py',
    'tools/product.py', 'tools/w03.py',
    'customer/w05/solution.py', 'customer/w05/service.py',
    'customer/w05/member.linkml.yaml', 'customer/w05/agent_adapter.py',
    'customer/w05/agent_adapter_current.py',
    'platform/fde_product/metrics/engine.py',
    'platform/fde_product/w05/projection.py',
    'platform/fde_product/w05/prepare.py',
    'platform/fde_product/w05/binding.py',
    'product/system_prompt.txt', 'product/w03_intent_prompt.txt',
    'product/w03_answer_prompt.txt',
    'templates/w03/dimension_targets.json',
    'templates/w03/models/members.sql', 'templates/w03/models/stores.sql',
    'templates/w03/models/orders.sql', 'templates/w03/models/cards.sql',
    'templates/w03/models/time_spine.sql', 'templates/w03/models/time_spine.yml',
    'sample_data/manifest.json', 'sample_data/coverage.csv',
    'sample_data/members.csv', 'sample_data/stores.csv', 'sample_data/orders.csv',
)


def _file(root, name):
    p = root / name
    if p.is_symlink() or not p.resolve().is_relative_to(root):
        raise ValueError('PACKAGE_RUNTIME_EXTERNAL:' + name)
    return p


def inventory(root):
    root = Path(root).resolve()
    files = {}
    for name in REQUIRED:
        p = _file(root, name)
        if not p.is_file():
            raise ValueError('PACKAGE_RUNTIME_MISSING:' + name)
        files[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return files


def _verify_copied(target, expected):
    """Return the declared version only when the copied bytes still match it."""
    for name, digest in expected.items():
        p = _file(target, name)
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError('PACKAGE_COPY_CHANGED:' + name)
    return dict(expected)


def copy_runtime(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    expected = inventory(source)
    # Check all conflicts before creating or copying anything.
    for name, digest in expected.items():
        p = _file(target, name)
        if p.exists() and (not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest):
            raise ValueError('PACKAGE_RUNTIME_CONFLICT:' + name)
    for name in expected:
        p = target / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            shutil.copy2(source / name, p)
    return _verify_copied(target, expected)


def copy_report_evidence(source, target):
    """Complete a native export using exactly the report's original references."""
    source, target = Path(source).resolve(), Path(target).resolve()
    report = json.loads((target / 'artifacts/w05/mvp_v1_report.json').read_text())
    expected = {}
    for name in report['baseline_evidence'] + report['current_evidence']:
        if not isinstance(name, str) or Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError('PACKAGE_EVIDENCE_PATH')
        p = _file(source, name)
        if not p.is_file():
            raise ValueError('PACKAGE_EVIDENCE_MISSING:' + name)
        expected[name] = hashlib.sha256(p.read_bytes()).hexdigest()
        dest = _file(target, name)
        if dest.exists() and (not dest.is_file() or hashlib.sha256(dest.read_bytes()).hexdigest() != expected[name]):
            raise ValueError('PACKAGE_EVIDENCE_CONFLICT:' + name)
    for name in expected:
        p = target / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            shutil.copy2(source / name, p)
    return _verify_copied(target, expected)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check-runtime', 'copy-evidence'])
    parser.add_argument('--source', default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--submission')
    args = parser.parse_args()
    if args.command == 'copy-evidence' and not args.submission:
        parser.error('--submission is required for copy-evidence')
    files = copy_report_evidence(args.source, args.submission) if args.command == 'copy-evidence' else inventory(args.source)
    print(json.dumps({'success': True, 'files': files}, ensure_ascii=False, indent=2))
