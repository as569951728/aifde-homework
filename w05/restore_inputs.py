"""Restore version-matched inputs from a user's local W05 folder. No network."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def inside(root,name):
    path=Path(name)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Unsafe relative input path')
    result=(root/path).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError('Input path escapes root')
    return result


def restore(source,destination,items):
    source,destination=Path(source).resolve(),Path(destination).resolve()
    pending=[]
    for name,item in items.items():
        target=inside(destination,name);original=inside(source,item['source'])
        if not original.is_file() or digest(original)!=item['sha256']:
            raise ValueError('Missing or mismatched local input: '+item['source'])
        if target.exists():
            if not target.is_file() or digest(target)!=item['sha256']:
                raise ValueError('Existing local file differs: '+name)
        else:pending.append((original,target))
    for original,target in pending:
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(original,target)
    return len(pending)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True,help='Original local W05 directory containing 实操工程-v3')
    args=parser.parse_args();root=Path(__file__).resolve().parent
    manifest=json.loads((root/'LOCAL-INPUTS.json').read_text())
    print(json.dumps({'restored':restore(args.source,root,manifest['inputs']),'network_used':False}))
