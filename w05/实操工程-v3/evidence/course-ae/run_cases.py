"""Course A-C live DeepSeek; D/E have separately retained direct checks."""
from pathlib import Path
import json,sys,subprocess,hashlib
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.runtime import MemberService
read=lambda p:json.loads(p.read_text())
def save(p,d):
 if p.exists():raise ValueError('NEW_OUTPUT_REQUIRED:'+str(p))
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
home=ROOT/'work/home-w05-course-ae-20261202-run01'
def direct():
 s=MemberService(home/'member-binding.json')
 for request in sorted((HERE/'requests').glob('*.json')):
  q=read(request);r=s.call(q['name'],q['args']);save(HERE/'direct'/request.name,r)
  print('direct',request.stem,r.get('status'),r.get('review_totals'),flush=True)
def live(label,session=None,attempt='01'):
 if (HERE/'LIVE_PAUSED.json').exists():
  print('agent',label,'paused_before_external_call',flush=True);return None
 out=HERE/'agent'/f'{label}-attempt{attempt}.json';out.parent.mkdir(exist_ok=True)
 if out.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
 cmd=[sys.executable,'tools/w05_deepseek.py','run','--home',str(home),'--text',read(HERE/'questions-before-run.json')[label]]
 if session:cmd+=['--session',session]
 with out.open('w') as f,(out.with_suffix('.stderr.log')).open('w') as err:
  process=subprocess.run(cmd,cwd=ROOT,stdout=f,stderr=err)
 if process.returncode:print('agent',label,'process_failed',process.returncode,flush=True);return None
 r=read(out);print('agent',label,r.get('session_id'),r.get('status'),r.get('result',{}).get('validation_code'),r.get('result',{}).get('summary','')[:160],flush=True)
 return r
if __name__=='__main__':
 if len(sys.argv)>1 and sys.argv[1]=='direct':direct()
 elif len(sys.argv)>1:
  live(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else None,sys.argv[3] if len(sys.argv)>3 else '01')
 else:
  a=live('A1')
  if a and a.get('session_id'):live('A2',a['session_id'])
  for label in ['B-1203','B-1004','C-phone','C-unknown','E-buyer']:live(label)
