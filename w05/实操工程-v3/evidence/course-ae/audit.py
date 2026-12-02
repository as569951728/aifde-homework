"""Current stage: requirements, preserved inputs, dependencies, delivery and secrets."""
from pathlib import Path
import json,hashlib,sqlite3,os,re,sys,zipfile
from html.parser import HTMLParser
ROOT=Path(__file__).resolve().parents[2];PROJECT=ROOT.parents[1];HERE=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
checks={}
def ck(k,v):checks[k]=bool(v)
h=read(HERE/'handoff.json');v=read(HERE/'case-validation.json');run=read(HERE/'regression02/results.json');ex=read(HERE/'export-validation.json')
ck('course_A_E_independent_check',v['success'] and v['all_course_A_E_verified']);ck('392_tests',run['success'] and run['tests_run']==392 and not run['errors'] and not run['failures'] and not run['skipped'])
for f,value in run['test_files'].items():ck('test_file:'+f,sha(ROOT/f)==value)
for f,value in h['implementation_sha256'].items():ck('implementation:'+f,sha(ROOT/f)==value)
protected=read(ROOT/'setup/20261201-evidence-import/baseline.json')['protected']
for f,value in protected.items():ck('protected:'+f,sha(PROJECT/f)==value)
prepared=ROOT/'artifacts/w05/service-integration-20261201-run01'
inputs=read(prepared/'prepared-inputs.json')['files']
for f,value in inputs.items():ck('prepared_input:'+f,sha((prepared/f).resolve())==value)
for home in ['work/home-w05-service-20261201-run01','work/home-w05-course-ae-20261202-run01','work/home-w05-course-ae-20261202-run02']:
 binding=ROOT/home/'member-binding.json'
 for f,value in read(binding)['module_dependencies'].items():ck('binding:'+home+':'+f,sha((binding.parent/f).resolve())==value)
ck('D_definition_changed_only_isolated_scope',read(HERE/'D-run01/validation.json')['success'])
ck('old_agent_preserved',sha(ROOT/'customer/w05/agent_adapter.py')==read(ROOT/'setup/20261202-rule-adoption-deepseek/handoff.json')['implementation_sha256']['customer/w05/agent_adapter.py'])
ck('old_launcher_preserved_before_change',sha(HERE/'before/tools/w05_deepseek.py')==read(ROOT/'setup/20261202-rule-adoption-deepseek/handoff.json')['implementation_sha256']['tools/w05_deepseek.py'])
inbox=ROOT/'work/evidence-inbox-20261201-run02';con=sqlite3.connect('file:'+str(inbox/'inbox.sqlite3')+'?mode=ro',uri=True)
counts={t:con.execute('select count(*) from '+t).fetchone()[0] for t in ['records','events','conflicts']};con.close();ck('no_new_business_proofs',all(x==0 for x in counts.values()))
ck('red_tests_preserved','FAILED (failures=5)' in (HERE/'facts-red.log').read_text())
ck('network_failure_preserved',any(o['result'].get('code')=='MODEL_NETWORK_ERROR' or o['result'].get('error',{}).get('code')=='MODEL_NETWORK_ERROR' for o in read(HERE/'agent/A1-attempt03.json')['observations']) or 'MODEL_NETWORK_ERROR' in (HERE/'agent/A1-attempt03.json').read_text())
ck('public_synthetic_provenance',read(HERE/'public-synthetic-data-provenance.json')['quote'] in (ROOT.parent/'05_作业任务书.md').read_text())
ck('auto_review_history_preserved',(HERE/'auto-review-rejection-preserved.json').exists())
ck('same_question_retry',v['agent_cases']['A1']['session_id']==v['agent_cases']['A2']['session_id'])
ck('public_precheck',read(HERE/'precheck.json')['passed'])
package=Path(ex['submission']);zip_path=Path(ex['zip']);manifest=read(package/'file-manifest.json')
for f,value in manifest['files'].items():ck('package:'+f,sha(package/f)==value)
ck('zip_matches',sha(zip_path)==ex['zip_sha256'])
with zipfile.ZipFile(zip_path) as z:
 ck('zip_crc',z.testzip() is None);ck('zip_root_layout',all(any(n.startswith(prefix) for n in z.namelist()) for prefix in ['customer/','artifacts/','docs/','requests/']))
 ck('zip_no_raw_corpus_or_environment',not any(n.startswith('data/') or '.venv/' in n or 'model-env' in n for n in z.namelist()))
class Page(HTMLParser):
 def __init__(self):super().__init__();self.ids=[];self.links=[]
 def handle_starttag(self,t,a):
  d=dict(a)
  if 'id' in d:self.ids.append(d['id'])
  if t=='a' and 'href' in d:self.links.append(d['href'])
for p in [PROJECT/'W05-course-validation.html',PROJECT/'W05-test-suite.html',ROOT/'开始这里.html',PROJECT/'tmp/W05-I1-review.html',PROJECT/'W05/本地交付/W05-I1-review.html']:
 text=p.read_text();page=Page();page.feed(text);ck('html:'+str(p),len(page.ids)==len(set(page.ids)) and all(x[1:] in page.ids for x in page.links if x.startswith('#')))
 for match in re.finditer(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>',text,re.S):ck('embedded:'+str(p)+str(match.start()),read(HERE/'handoff.json')==json.loads(match[1])['current_course_validation'])
ck('current_reading_copy',sha(PROJECT/'W05-course-validation.html')==sha(PROJECT/'W05/本地交付/outputs/w05-course-validation-20261202/W05-course-validation.html'))
ck('fixed_entry_copy',sha(PROJECT/'tmp/W05-I1-review.html')==sha(PROJECT/'W05/本地交付/W05-I1-review.html'))
for f,value in read(HERE/'delivery-before.json').items():ck('backup:'+f,sha(HERE/'before'/f)==value)
for rel in ['setup/20261130-business-clarification/plan.json','setup/20261130-requirements-design/design.json','setup/20261130-detailed-design/design.json','setup/20261129-readiness/readiness.json','artifacts/w05/mvp_v1_report.json']:ck('current_plan:'+rel,read(ROOT/rel)['current_course_validation']==h)
local=read(PROJECT/'W05/本地交付/本地文件清单.json');ck('current_delivery_stage',local['policy']['project_stage']==h['summary'])
for f,info in local['files'].items():ck('local_manifest:'+f,sha(Path(f))==info['sha256'])
secrets=[v.encode() for k in ['FDE_MODEL_KEY','DEEPSEEK_API_KEY'] if (v:=os.environ.get(k)) and len(v)>12]
files=[p for p in HERE.rglob('*') if p.is_file() and p.suffix in ['.json','.log','.py','.md','.html']]+[PROJECT/'W05-course-validation.html',ROOT/'customer/w05/agent_adapter_current.py']
leaks=[str(p) for p in files if any(s in p.read_bytes() for s in secrets)];ck('secret_scan',not leaks)
failed=[k for k,v in checks.items() if not v]
save(HERE/'validation.json',{'success':not failed,'checks':checks,'failed':failed,'tests':392,'protected_files':len(protected),'prepared_inputs':len(inputs),'full_course_A_E_verified':True,'exported':True,'full_rebuild_after_unpack':False,'business_acceptance':False,'browser_visual_check':False,'secret_leaks':len(leaks)})
save(HERE/'change-audit.json',{'scope':'课程A—E原题/独立预期/直接与DeepSeek验证、当前详情与建议事实契约、392测试、导出自检和本地文档同步','result':'完成本轮范围；清洁目录全量重建和正式业务验收仍待后续','evidence':['case-validation.json','regression02/results.json','D-run01/validation.json','export-validation.json','precheck.json','validation.json'],'synchronized':['需求→预期→原题→直接接口→真实DeepSeek→原文逐项核对','当前适配器与DeepSeek启动入口、测试索引、当前计划和报告、HTML、本地副本及清单','代码与全部实际依赖、派生输入、状态、原始验证证据、可重定位请求→本地ZIP'], 'failures_retained':['自动审批曾按私有数据拦截；任务书明确公开合成数据后恢复，无绕过','旧Agent多余圈选错误、网络错误、自由文本新增待办；按原题回归','验证驱动resolve签名与文字断言修正，预期业务规则不变'], 'unchanged':['正式客户身份/联系/指标规则、原W04和课程原始数据、正式财务订单','旧适配器与旧现行绑定；D只在独立副本修改冲突呈现','真实补证/采用/关闭0、精确自然人数待核、不触达不发券不改记录'], 'deferred':['ZIP解压后新目录全量prepare/bind重建验证','真实缺证及其业务核定、工时基线、正式验收','迁移更正/缺账户恢复/其它自由备注采用与跨运行看板'], 'not_required':['不上传ChatGPT或其它文件服务器，不自动交作业','不重谈课程已签SOW，不编造费用/提效比例或人工工时'], 'limits':['公开checker不是业务规则或课程教师评分','HTML检查结构与本地副本，未做浏览器视觉复核']})
print(json.dumps({'success':not failed,'checks':len(checks),'failed':failed,'tests':392,'protected':len(protected),'zip_bytes':ex['zip_bytes']},ensure_ascii=False))
if failed:sys.exit(1)
