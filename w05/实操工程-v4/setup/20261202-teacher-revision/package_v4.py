"""Portable local review package, preserving prior archives and checking copied bytes."""
from pathlib import Path
import json,shutil,subprocess,sys,hashlib,zipfile,os
R=Path(__file__).resolve().parents[2];H=Path(__file__).resolve().parent;O=R/'work/submission-v4';P=R/'work/prepared-v4';PROJECT=R.parents[1]
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n')
def tree(src,dst):shutil.copytree(src,dst,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store','node_modules','.venv'))
def cp(src,dst):dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
with (H/'export.log').open('w') as stream:subprocess.run([sys.executable,'tools/w05.py','export','--input','requests/export.json','--output',str(O)],cwd=R,stdout=stream,stderr=subprocess.STDOUT,check=True)
for folder in ['customer','platform','tools','product','templates','sample_data','tests','docs','acceptance','requests','evidence']:
 tree(R/folder,O/folder)
for folder in ['work/inputs','work/library']:tree(R/folder,O/folder)
for folder in ['state','library']:tree(P/folder,O/'artifacts/w05'/folder)
# Original A-E evidence and every declared report reference remain available.
for folder in ['20261202-course-ae','20261202-gap-fixes-acceptance/nl-scope']:
 tree(R/'setup'/folder,O/'setup'/folder)
# Copy this revision excluding package output and temporary console snapshots.
for p in H.rglob('*'):
 if p.is_file() and 'before-console' not in p.parts and '__pycache__' not in p.parts and p.suffix!='.pyc':cp(p,O/p.relative_to(R))
sys.path.insert(0,str(R/'tools'));from w05_package import copy_runtime,copy_report_evidence
runtime=copy_runtime(R,O);refs=copy_report_evidence(R,O)
for name in ['README.md','AGENTS.md','requirements-w05.lock.txt']:cp(R/name,O/name)
app=R.parent/'acceptance-console'
for p in app.iterdir():
 if p.is_file() and (p.suffix in ['.py','.json','.md','.command','.html','.css'] or p.name=='package-lock.json'):cp(p,O/'acceptance-console'/p.name)
for folder in ['src','dist']:tree(app/folder,O/'acceptance-console'/folder)
# package README replaces historical console guide; local guide is the same current instructions.
cp(app/'README.md',O/'acceptance-console/README.md')
# Prior stage snapshots are explicitly historical, never a second current report.
required=['customer/w05/solution.py','customer/w05/member.linkml.yaml','requirements-w05.lock.txt','artifacts/w05/model-build.json','artifacts/w05/model-binding.json','artifacts/w05/member_master.csv','artifacts/w05/reconciliation.json','artifacts/w05/ontology.yaml','artifacts/w05/mvp_v1_report.json','docs/w05/business_model.md','requests/prepare.json','requests/bind.json','requests/export.json']
checks={n:(O/n).is_file() for n in required}
checks['all_report_references_exist']=all((O/n).is_file() and sha(R/n)==sha(O/n) for n in read(O/'artifacts/w05/mvp_v1_report.json')['baseline_evidence']+read(O/'artifacts/w05/mvp_v1_report.json')['current_evidence'])
checks['state_exact_files_and_hashes']=all(sha(p)==sha(O/'artifacts/w05/state'/p.name) for p in (P/'state').iterdir() if p.is_file())
checks['library_exact_files_and_hashes']=all(sha(p)==sha(O/'artifacts/w05/library'/p.relative_to(P/'library')) for p in (P/'library').rglob('*') if p.is_file())
checks['tested_sources_exact']=all(sha(R/n)==sha(O/n)==h for n,h in read(H/'regression01/results.json')['test_files'].items())
checks['teacher_checker_unchanged']=sha(O/'tools/w05_check.py')==sha(R.parent/'实操工程-v3/tools/w05_check.py')
checks['no_raw_csv']=not (O/'data').exists()
checks['no_runtime_database_or_env']=not any(p.suffix in ['.sqlite','.duckdb'] or p.name in ['.env','.env.local'] or '.venv' in p.parts for p in O.rglob('*'))
secret_values=[v.encode() for k in ['FDE_MODEL_KEY','DEEPSEEK_API_KEY'] if (v:=os.environ.get(k)) and len(v)>12]
checks['no_configured_credentials']=not any(any(v in p.read_bytes() for v in secret_values) for p in O.rglob('*') if p.is_file())
with (H/'precheck.log').open('w') as stream:subprocess.run([sys.executable,'tools/w05_check.py','--submission',str(O),'--prepared',str(P),'--binding',str(R/'work/home-v4/member-binding.json'),'--output',str(O/'artifacts/w05/precheck.json')],cwd=R,stdout=stream,stderr=subprocess.STDOUT,check=True)
pre=read(O/'artifacts/w05/precheck.json');dump(H/'public-precheck.json',pre);checks['public_checker']=pre['passed'];checks['precheck_in_required_location']=(O/'artifacts/w05/precheck.json').is_file()
layout={'success':all(checks.values()),'checks':checks,'failed':[k for k,v in checks.items() if not v],'formal_acceptance':False};dump(H/'submission-layout.json',layout)
assert layout['success'],layout['failed']
for n in ['public-precheck.json','submission-layout.json']:cp(H/n,O/'setup/20261202-teacher-revision'/n)
files={str(p.relative_to(O)):sha(p) for p in O.rglob('*') if p.is_file()};dump(O/'file-manifest.json',{'files':files,'formal_acceptance':False,'full_rebuild_after_unpack':False})
zip_path=PROJECT/'W05-course-submission-20261202-v4.zip'
if zip_path.exists():raise ValueError('NEW_ZIP_REQUIRED')
with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for p in sorted(O.rglob('*')):
  if p.is_file():z.write(p,str(p.relative_to(O)))
with zipfile.ZipFile(zip_path) as z:
 assert z.testzip() is None
 for n,h in files.items():assert hashlib.sha256(z.read(n)).hexdigest()==h,n
result={'success':True,'zip':str(zip_path),'zip_sha256':sha(zip_path),'zip_bytes':zip_path.stat().st_size,'files':len(files)+1,'public_checks':len(pre['checks']),'layout_checks':len(checks),'zip_readback_all_files':True,'uploaded':False,'formal_acceptance':False,'full_rebuild_after_unpack':False}
dump(H/'package-validation.json',result);print(json.dumps(result,ensure_ascii=False))
