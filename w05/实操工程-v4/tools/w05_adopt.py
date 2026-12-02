#!/usr/bin/env python3
"""Versioned local transaction adoption. All reports use new paths."""
from pathlib import Path
import argparse,importlib.util,json
ROOT=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('qinghe_transaction_adoption',ROOT/'customer/w05/transaction_adoption.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['stage','execute','reconcile','activate','close','reopen','service-call','status']);p.add_argument('--run',required=True);p.add_argument('--input');p.add_argument('--output',required=True);a=p.parse_args();out=Path(a.output)
 if out.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
 if a.command in ['stage','activate','close','reopen','service-call'] and not a.input:p.error('--input required')
 request=m.read_json(a.input) if a.input else None
 if a.command=='stage':r=m.AdoptionRun.create(**request,output=a.run).status()
 else:
  run=m.AdoptionRun(a.run)
  if a.command=='execute':r=run.execute()
  elif a.command=='reconcile':r=run.reconcile()
  elif a.command=='activate':r=run.activate(request)
  elif a.command in ['close','reopen']:r=getattr(run,a.command)(request['issue_id'],request['review'])
  elif a.command=='service-call':r=run.call(request['name'],request['args'])
  else:r=run.status()
 m.dump(out,r);print(json.dumps({'command':a.command,'output':str(out),'state':r.get('state'),'passed':r.get('passed'),'active':r.get('active')},ensure_ascii=False))
if __name__=='__main__':main()
