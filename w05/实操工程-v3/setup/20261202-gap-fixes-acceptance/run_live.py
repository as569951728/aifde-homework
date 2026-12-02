"""Real DeepSeek regression on course-public synthetic records; no credentials logged."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib,json,subprocess,sys
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
paths=['customer/w05/solution.py','customer/w05/agent_adapter_current.py','tools/w05_deepseek.py']
frozen={n:sha(ROOT/n) for n in paths}
(HERE/'nl-scope/frozen-implementation.json').write_text(json.dumps(frozen,indent=2)+'\n')
cases=read(HERE/'nl-scope/cases.json')
questions=read(ROOT/'evidence/course-ae/questions-before-run.json')
cases += [{'id':n,'question':questions[n]} for n in ['A1','C-unknown']]
records=[];session=None
def codes(v):
 if isinstance(v,dict):
  for k,x in v.items():
   if k in ('code','error','validation_code') and isinstance(x,str):yield x
   yield from codes(x)
 elif isinstance(v,list):
  for x in v:yield from codes(x)
for case in cases:
 for attempt in [1,2]:
  assert all(sha(ROOT/n)==h for n,h in frozen.items()),'IMPLEMENTATION_CHANGED'
  stem=case['id']+'-attempt'+str(attempt);dest=HERE/'nl-scope/results'/(stem+'.json')
  if dest.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
  args=[sys.executable,'tools/w05_deepseek.py','run','--home','work/home-v3','--text',case['question']]
  if case['id']=='C-unknown' and session:args+=['--session',session]
  with dest.open('w') as out,dest.with_suffix('.stderr.log').open('w') as err:
   proc=subprocess.run(args,cwd=ROOT,stdout=out,stderr=err,timeout=720)
  try:d=read(dest)
  except (ValueError,OSError):d={}
  c=sorted(set(codes(d)));network=any(x in c for x in ['MODEL_NETWORK_ERROR','MODEL_TIMEOUT','MODEL_HTTP_ERROR','MODEL_CONNECTION_ERROR'])
  rec={'case_id':case['id'],'attempt':attempt,'at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),'result_file':str(dest.relative_to(HERE)),'exit_code':proc.returncode,'status':d.get('status'),'validation_passed':d.get('result',{}).get('validation_passed'),'codes':c,'network_failure':network,'session_id':d.get('session_id'),'question_sha256':hashlib.sha256(case['question'].encode()).hexdigest()}
  records.append(rec);print(json.dumps(rec,ensure_ascii=False),flush=True)
  dest.with_name(stem+'-metadata.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2)+'\n')
  if case['id']=='A1':session=d.get('session_id')
  if not network:break
(HERE/'nl-scope/run-results.json').write_text(json.dumps({'attempts':records,'frozen_implementation':frozen,'formal_acceptance':False},ensure_ascii=False,indent=2)+'\n')
