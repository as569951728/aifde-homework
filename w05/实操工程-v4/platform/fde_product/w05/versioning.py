"""Capture every declared preparation input before running; never bless later drift."""
import os
from pathlib import Path
from .records import read_json,sha

def capture_inputs(prepared,paths):
 base=Path(prepared).resolve()
 return {'version':'w05-prepared-inputs-1','files':{os.path.relpath(p,base):sha(p) for p in sorted({Path(p).resolve() for p in paths})}}

def verify_inputs(prepared,manifest=None):
 base=Path(prepared).resolve();manifest=manifest or read_json(base/'prepared-inputs.json')
 if manifest.get('version')!='w05-prepared-inputs-1' or not manifest.get('files'):raise ValueError('PREPARATION_INPUT_MANIFEST_REQUIRED')
 for name,expected in manifest['files'].items():
  p=(base/name).resolve()
  if not p.is_file() or sha(p)!=expected:raise ValueError('PREPARATION_INPUT_CHANGED_REPREPARE_REQUIRED:'+name)
 return manifest
