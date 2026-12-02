#!/usr/bin/env python3
"""Offline delivery validation, exact raw restoration and fresh-binding export."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()
def read(p):
    return json.loads(Path(p).read_text())
def dump(p, value):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
def safe(root,name):
    p=root/name
    if Path(name).is_absolute() or '..' in Path(name).parts or p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
        raise ValueError('UNSAFE_DELIVERY_PATH:'+name)
    return p

def check_files(root, expected):
    failures=[]
    for name,wanted in expected.items():
        p=safe(root,name)
        if not p.is_file() or sha(p)!=wanted:failures.append(name)
    if failures:raise ValueError('DELIVERY_HASH_OR_MISSING:'+','.join(failures))
    return len(expected)

def restore(raw):
    expected=read(ROOT/'requests/raw-input-provenance.json')['raw_files_sha256']
    raw=Path(raw).resolve();check_files(raw,expected)
    dest=ROOT/'data/w05-v2'
    if dest.exists():raise ValueError('NEW_RAW_DIRECTORY_REQUIRED')
    for name in expected:
        p=dest/name;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(raw/name,p)
    check_files(dest,expected)
    return {'raw_files':len(expected),'sha256_verified':True,'extra_source_files_not_copied':True}

def preflight():
    manifest=read(ROOT/'file-manifest.json')['files']
    count=check_files(ROOT,manifest)
    raw=read(ROOT/'requests/raw-input-provenance.json')['raw_files_sha256']
    check_files(ROOT/'data/w05-v2',raw)
    dependencies=read(ROOT/'delivery/test-dependencies.json')
    check_files(ROOT,{n:v['sha256'] for n,v in dependencies['observed_reads'].items()})
    check_files(ROOT,dependencies['test_files_unchanged'])
    for name in ['artifacts/w05/data-review-20261201-run01/manifest.json']:
        parent=ROOT/Path(name).parent
        check_files(parent,read(ROOT/name)['outputs'])
    expected=read(ROOT/'evidence/course-ae/expected-before-run.json')
    check_files(ROOT,expected['input_hashes'])
    return {'passed':True,'archive_files':count,'raw_files':len(raw),'observed_test_inputs':len(dependencies['observed_reads']),
            'test_files':len(dependencies['test_files_unchanged']),'old_review_manifest_output_closure':True,'frozen_business_expectation_inputs':True}

def seal(root):
    files={str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file() and p.name!='file-manifest.json' and '__pycache__' not in p.parts and p.suffix!='.pyc'}
    dump(root/'file-manifest.json',{'version':'V4.1','files':files,'formal_acceptance':False})

def fresh_export(output):
    output=Path(output).resolve()
    if output.exists():raise ValueError('NEW_EXPORT_REQUIRED')
    # Enforce the unchanged input package before using any copied evidence.
    preflight()
    request=read(ROOT/'requests/export.json')
    binding=ROOT/request['binding']
    if not binding.is_file():raise ValueError('NEW_BINDING_REQUIRED')
    subprocess.run([sys.executable,'tools/w05.py','export','--input','requests/export.json','--output',str(output)],cwd=ROOT,check=True)
    generated={str(p.relative_to(output)):sha(p) for p in output.rglob('*') if p.is_file()}
    files=read(ROOT/'file-manifest.json')['files']
    for name in files:
        # Never replace new native export with old exported artifacts/precheck.
        if name in generated or name=='artifacts/w05/precheck.json':continue
        src=ROOT/name;dest=output/name
        dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dest)
    check_files(output,generated)
    dump(output/'delivery/export-lineage.json',{
        'version':'V4.1','fresh_export':True,'binding_path_at_export':str(binding),
        'binding_sha256':sha(binding),'prepared_inputs_sha256':sha(ROOT/request['prepared']/'prepared-inputs.json'),
        'source_package_manifest_sha256':sha(ROOT/'file-manifest.json'),
        'generated_not_overwritten':True,'generated_files':generated,
        'notice':'Absolute paths identify this historical export execution, not reusable paths. Every new directory binding requires a new export.'})
    # Save the actual matching binding bytes as evidence, not an active home.
    p=output/'delivery/export-binding-snapshot.json';shutil.copy2(binding,p)
    check=output/'artifacts/w05/precheck.json'
    subprocess.run([sys.executable,'tools/w05_check.py','--submission',str(output),'--prepared',request['prepared'],'--binding',str(binding),'--output',str(check)],cwd=ROOT,check=True)
    if not read(check)['passed']:raise ValueError('PUBLIC_CHECK_FAILED')
    seal(output)
    return {'export':str(output),'public_checks':len(read(check)['checks']),'passed':True,'binding_sha256':sha(binding)}

def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='command',required=True)
    r=s.add_parser('restore-raw');r.add_argument('--source',required=True)
    s.add_parser('preflight')
    r=s.add_parser('export');r.add_argument('--output',required=True)
    a=p.parse_args()
    value=restore(a.source) if a.command=='restore-raw' else preflight() if a.command=='preflight' else fresh_export(a.output)
    print(json.dumps(value,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
