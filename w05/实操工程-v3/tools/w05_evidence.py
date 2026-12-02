#!/usr/bin/env python3
"""Local supplement inbox CLI. Never changes the prepared/runtime member service."""
import argparse,importlib.util,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('qinghe_evidence_import',ROOT/'customer/w05/evidence_import.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['init','import','review','plan','status']);p.add_argument('--inbox',required=True);p.add_argument('--input');p.add_argument('--template');p.add_argument('--plan-dir');p.add_argument('--output',required=True);a=p.parse_args();out=Path(a.output)
 if out.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
 if a.command!='status' and not a.input:p.error('--input is required')
 if a.command=='plan' and not a.plan_dir:p.error('--plan-dir is required')
 if a.command=='init':r=m.EvidenceInbox.initialize(a.inbox,json.loads(Path(a.input).read_text())).summary()
 else:
  inbox=m.EvidenceInbox(a.inbox)
  if a.command=='import':r=inbox.intake(a.input,template_id=a.template)
  elif a.command=='review':r=inbox.review(json.loads(Path(a.input).read_text()))
  elif a.command=='plan':r=inbox.plan(json.loads(Path(a.input).read_text())['keys'],a.plan_dir)
  else:r=inbox.summary()
 out.parent.mkdir(parents=True,exist_ok=True);m.save(out,r)
 print(json.dumps({'output':str(out),'command':a.command,'counts':r.get('counts'),'record_count':r.get('record_count'),'runtime_activated':False},ensure_ascii=False))
if __name__=='__main__':main()
