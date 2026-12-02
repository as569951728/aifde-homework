"""Course export + explicit dependencies; local, no upload and no raw corpus copy."""
from pathlib import Path
import json,shutil,subprocess,sys,hashlib,zipfile,os
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
OUT=ROOT/'artifacts/w05/submission-20261202-run01'
P=ROOT/'artifacts/w05/service-integration-20261201-run01'
BIND=ROOT/'work/home-w05-course-ae-20261202-run02/member-binding.json'
def save(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
def cp(src,dst):dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
def tree(src,dst):shutil.copytree(src,dst,ignore=shutil.ignore_patterns('__pycache__','*.pyc','node_modules','.DS_Store'))
read=lambda p:json.loads(p.read_text())
report=read(ROOT/'artifacts/w05/mvp_v1_report.json')
# The public checker expects file paths; keep the original structured note separately.
report['current_evidence_metadata']=[x for x in report['current_evidence'] if isinstance(x,dict)]
report['current_evidence']=[x if isinstance(x,str) else x['path'] for x in report['current_evidence']]
save(HERE/'submission-report.json',report)
save(HERE/'export-request.json',{'prepared':str(P.relative_to(ROOT)),'mvp_report':str((HERE/'submission-report.json').relative_to(ROOT)),'customer_code':'customer/w05/solution.py','binding':str(BIND.relative_to(ROOT))})
with (HERE/'export.log').open('w') as f:
 subprocess.run([sys.executable,'tools/w05.py','export','--input',str(HERE/'export-request.json'),'--output',str(OUT)],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,check=True)
for source,destination in [(P/'state',OUT/'artifacts/w05/state'),(P/'library',OUT/'artifacts/w05/library')]:tree(source,destination)
for f in (ROOT/'customer/w05').iterdir():
 if f.is_file() and f.suffix in ['.py','.json','.yaml']:cp(f,OUT/'customer/w05'/f.name)
tree(ROOT/'platform/fde_product',OUT/'platform/fde_product')
tree(ROOT/'product',OUT/'product')
for name in ['w05.py','w05_check.py','w05_deepseek.py','w05_evidence.py','w05_adopt.py','w05_adopt_rules.py','product.py']:
 cp(ROOT/'tools'/name,OUT/'tools'/name)
cp(ROOT/'docs/w05/business_model.md',OUT/'docs/w05/business_model.md')
for n in ['test_course_e_boundaries.py','test_course_agent_facts.py','test_agent_adapter.py','test_customer_identity.py','test_service_integration.py']:
 cp(ROOT/'tests/w05'/n,OUT/'tests/w05'/n)
# Derived CRM input is portable; original course raw exports remain external.
tree(ROOT/'artifacts/w05/data-review-20261201-run01/w04-compatible-cleaned',OUT/'work/inputs/w04-compatible-cleaned')
tree(ROOT/'work/library',OUT/'work/library')
for src,dst in [('artifacts/w05/data-review-20261201-run01/manifest.json','work/inputs/review-manifest.json'),('artifacts/w05/data-review-20261201-run01/quarantine.json','work/inputs/quarantine.json'),('setup/20261201-data-review/workbook-data.json','work/inputs/case-register.json')]:cp(ROOT/src,OUT/dst)
for rel in report['baseline_evidence']+report['current_evidence']:
 source=ROOT/rel
 if not source.is_file():raise ValueError('REPORT_EVIDENCE_NOT_FOUND:'+rel)
 cp(source,OUT/rel)
# Current original runs, questions and expectations, including failures.
for folder in ['agent','direct','requests','source-evidence','regression02']:
 tree(HERE/folder,OUT/'evidence/course-ae'/folder)
for f in HERE.iterdir():
 if f.is_file() and f.suffix in ['.json','.log','.py','.md'] and f.name not in ['submission-report.json','export-request.json']:
  cp(f,OUT/'evidence/course-ae'/f.name)
for name in ['before.json','after.json','validation.json','prepare.json','bind.json','prepare.log','bind.log']:
 cp(HERE/'D-run01'/name,OUT/'evidence/course-ae/D'/name)
tree(HERE/'D-run01/customer/w05',OUT/'evidence/course-ae/D/customer/w05')
save(OUT/'requests/prepare.json',{'raw':'data/w05-v2','w04_cleaned':'work/inputs/w04-compatible-cleaned','library':'work/library','code':'customer/w05/solution.py','service_inputs':{'review_manifest':'work/inputs/review-manifest.json','quarantine':'work/inputs/quarantine.json','case_register':'work/inputs/case-register.json'}})
save(OUT/'requests/bind.json',{'prepared':'work/rebuilt-prepared-1','home':'work/rebuilt-home-1','customer_code':'customer/w05/solution.py'})
save(OUT/'requests/export.json',{'prepared':'work/rebuilt-prepared-1','mvp_report':'artifacts/w05/mvp_v1_report.json','customer_code':'customer/w05/solution.py','binding':'work/rebuilt-home-1/member-binding.json'})
manifest=read(ROOT/'data/w05-v2/manifest.json')
save(OUT/'requests/raw-input-provenance.json',{'data_version':manifest.get('id'), 'raw_files_sha256':manifest['sha256'],'source':'课程发放qinghe-w05-v2.0-candidate.2；原始数据不重复打包','place_at':'data/w05-v2'})
(OUT/'README.md').write_text('''# W05 本地审阅与复跑包

本包是课程工程产物与运行证据，formal_acceptance=false；不代表业务验收、精确自然人数确认或营销授权。

本周任务书明确青禾是课程公开合成数据。原始数据不在包内；用 requests/raw-input-provenance.json 对照课程版本和哈希，放到 data/w05-v2。work/inputs 是本轮实际使用的派生CRM清洗输入及隔离台账；原W04不被覆盖。

在解压目录创建 Python 3.11 虚拟环境，安装 requirements-w05.lock.txt。模型凭据只通过环境变量配置，不写文件。

```sh
.venv/bin/python tools/w05.py prepare --input requests/prepare.json --output work/rebuilt-prepared-1
.venv/bin/python tools/w05.py bind --input requests/bind.json --output work/rebuilt-bind-1.json
.venv/bin/python tools/w05_deepseek.py run --home work/rebuilt-home-1 --text '填写原题；原题在 evidence/course-ae/questions-before-run.json'
.venv/bin/python tests/w05/test_course_e_boundaries.py
.venv/bin/python tests/w05/test_course_agent_facts.py
```

先核验派生输入，再在新目录 prepare/bind；不要将旧状态清单的历史来源路径改写成新运行。包内 artifacts/w05/state、model-build、model-binding 是原批次证据。复跑输出用新目录，并比较来源分组、净额和行为；本包尚未完成解压后的全量重建复跑。旧平台发布版本需要本包 platform、product、tools 与客户模块一同使用。

392 项完整测试记录见 evidence/course-ae/regression02/results.json；本包保留当前阶段少量可独立运行的验证代码，完整历史回归套件继续在原工程维护。历史失败、自动审批拦截与公开合成数据来源核对一并保留。没有业务补证、触达、发券或源系统写回。
''')
# Nothing in the deliverable may contain a configured secret.
secrets=[v.encode() for k in ['FDE_MODEL_KEY','DEEPSEEK_API_KEY'] if (v:=os.environ.get(k)) and len(v)>12]
for p in OUT.rglob('*'):
 if p.is_file() and any(secret in p.read_bytes() for secret in secrets):raise ValueError('SECRET_FOUND_IN_EXPORT')
with (HERE/'precheck.log').open('w') as f:
 result=subprocess.run([sys.executable,'tools/w05_check.py','--submission',str(OUT),'--prepared',str(P),'--binding',str(BIND),'--output',str(OUT/'artifacts/w05/precheck.json')],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
check=read(OUT/'artifacts/w05/precheck.json');save(HERE/'precheck.json',check)
if not check['passed']:raise ValueError('PUBLIC_PRECHECK_FAILED; retained evidence')
files={str(p.relative_to(OUT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.rglob('*') if p.is_file()}
save(OUT/'file-manifest.json',{'files':files,'formal_acceptance':False,'full_rebuild_after_unpack':'not_run'})
zip_path=ROOT.parents[1]/'W05-course-submission-20261202.zip'
if zip_path.exists():raise ValueError('NEW_ZIP_REQUIRED')
with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for p in sorted(OUT.rglob('*')):
  if p.is_file():z.write(p,str(p.relative_to(OUT)))
save(HERE/'export-validation.json',{'success':True,'submission':str(OUT),'zip':str(zip_path),'zip_bytes':zip_path.stat().st_size,'zip_sha256':hashlib.sha256(zip_path.read_bytes()).hexdigest(),'files':len(files)+1,'public_precheck_passed':True,'full_rebuild_after_unpack':False,'secret_leaks':0,'uploaded':False,'formal_acceptance':False})
print(json.dumps(read(HERE/'export-validation.json'),ensure_ascii=False))
