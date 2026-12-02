"""Fixed-version repeatability, preserve every first attempt and no retry selection."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib,json,subprocess,sys,time
R=Path(__file__).resolve().parents[2];H=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
plan=read(H/'repeat-plan.json');questions=read(R/plan['prompt_source']);out=H/'repeat-live'
if out.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
out.mkdir();paths=['customer/w05/solution.py','customer/w05/agent_adapter_current.py','work/home-v4/member-binding.json','docs/w05/business_model.md'];frozen={n:sha(R/n) for n in paths}
records=[];stop=False
for cid in plan['cases']:
 for trial in range(1,plan['repetitions_per_case']+1):
  if stop:continue
  assert all(sha(R/n)==h for n,h in frozen.items())
  dest=out/f'{cid}-{trial}.json';start=time.monotonic();error=None
  try:
   with dest.open('w') as output,dest.with_suffix('.stderr.log').open('w') as err:
    process=subprocess.run([sys.executable,'tools/w05_deepseek.py','run','--home','work/home-v4','--text',questions[cid]],cwd=R,stdout=output,stderr=err,timeout=300)
   d=read(dest);code=process.returncode
  except subprocess.TimeoutExpired:d={};code=None;error='RUN_TIMEOUT'
  except (ValueError,OSError):d={};code=None;error='NO_READABLE_RESULT'
  result=d.get('result') or {};obs=d.get('observations') or []
  summary=result.get('summary','');network=bool(error) or summary.startswith('MODEL_')
  grounded=result.get('validation_passed') is True and result.get('validation_code')=='GROUNDED' and 'model_claim' not in result
  if cid=='A1':fact=any(x.get('name')=='query_metrics' and x['result'].get('rows')==[[977933726]] for x in obs)
  else:fact=any(x.get('name')=='get_member' and x['result'].get('policy',{}).get('channels')=={'telephone':'unknown','sms':'unknown'} for x in obs) and not result.get('recommendations')
  row={'case_id':cid,'trial':trial,'session_id':d.get('session_id'),'at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),'seconds':round(time.monotonic()-start,2),'exit_code':code,'error':error,'network_failure':network,'validation_passed':grounded,'independent_fact_check':fact,'passed':grounded and fact and code==0,'result':str(dest.relative_to(R)),'prompt_sha256':hashlib.sha256(questions[cid].encode()).hexdigest()};records.append(row)
  stop=network
  report={'planned':6,'executed':len(records),'passed':sum(x['passed'] for x in records),'network_failures':sum(x['network_failure'] for x in records),'validation_rejections':sum(not x['validation_passed'] and not x['network_failure'] for x in records),'unexecuted':6-len(records),'pass_rate_executed':sum(x['passed'] for x in records)/len(records),'attempts':records,'frozen':frozen,'formal_acceptance':False,'limits':plan['limits'],'first_attempts_only':True,'success':len(records)==6 and all(x['passed'] for x in records)}
  (H/'repeat-evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps(row,ensure_ascii=False),flush=True)
