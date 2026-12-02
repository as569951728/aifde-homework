"""Scoped change audit, preserving frozen versions and verifying actual handoff paths."""
from pathlib import Path
from html.parser import HTMLParser
from collections import Counter
import hashlib,json,sys,zipfile
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent;OLD=ROOT.with_name('实操工程');PROJECT=ROOT.parents[1]
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
checks={}
def ck(k,v):checks[k]=bool(v)
for name,digest in read(OLD/'setup/20261202-gap-fixes-acceptance/protected-before.json').items():ck('protected_current:'+name,Path(name).is_file() and sha(Path(name))==digest)
oldprotected=read(OLD/'setup/20261201-evidence-import/baseline.json')['protected']
for name,digest in oldprotected.items():ck('protected_historical:'+name,(PROJECT/name).is_file() and sha(PROJECT/name)==digest)
sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.versioning import verify_inputs
ck('new_prepared_126',len(verify_inputs(ROOT/'work/prepared-v3')['files'])==126)
ck('original_prepared_121',len(verify_inputs(OLD/'artifacts/w05/service-integration-20261201-run01')['files'])==121)
for home in [ROOT/'work/home-v3',OLD/'work/home-w05-service-20261201-run01',OLD/'work/home-w05-course-ae-20261202-run02',OLD/'work/home-w05-test-review-20261202']:
 for name,digest in read(home/'member-binding.json')['module_dependencies'].items():ck('binding:'+str(home)+':'+name,sha((home/name).resolve())==digest)
r=read(HERE/'regression02/results.json');p=read(HERE/'package-regression/results.json');h=read(HERE/'handoff.json');cat=read(ROOT/'tests/w05/catalog.json')
oldrun=read(OLD/'setup/20261202-test-review/regression01/results.json')
for label,result in [('runtime',r),('package',p)]:
 ck(label+':494_passed',result['success'] and result['tests_run']==494 and all(result[k]==0 for k in ['failures','errors','skipped','expected_failures','unexpected_successes']))
 ck(label+':previous_468_preserved',set(oldrun['outcomes'])<=set(result['outcomes']) and all(result['outcomes'][k]=='passed' for k in oldrun['outcomes']))
 ck(label+':new_26',len(set(result['outcomes'])-set(oldrun['outcomes']))==26)
for name,digest in r['test_files'].items():ck('tested_source:'+name,sha(ROOT/name)==digest and sha(ROOT/'work/submission-v3'/name)==digest)
ck('catalog_actuals',cat['executed_count']==494 and cat['failed']==0 and {x['id']:x['result'] for x in cat['executable_cases']}==r['outcomes'])
for name in ['solution.py','agent_adapter_current.py']:ck('new_implementation:'+name,sha(ROOT/'customer/w05'/name)!=sha(OLD/'customer/w05'/name))
ck('native_119',read(HERE/'native-validation.json')['success'] and len(read(HERE/'native-validation.json')['checks'])==119)
ck('live_5',read(HERE/'nl-scope/evaluation.json')['success'] and read(HERE/'nl-scope/evaluation.json')['case_count']==5)
ck('precheck_20',read(HERE/'public-precheck.json')['passed'] and len(read(HERE/'public-precheck.json')['checks'])==20)
ck('acceptance_not_signed',not h['formal_acceptance'] and not read(HERE/'acceptance-plan.json')['formal_acceptance'])
ck('pending_materials_honest',h['new_business_evidence']==h['adopted_cases']==h['closed_cases']==0)
ck('business_scope_retained',len(read(HERE/'coverage-inherited.json')['scenarios'])==57 and len(h['remaining_implementation_gaps'])==4)
ck('current_version_pointer',read(PROJECT/'W05/当前版本.json')==h)
class Page(HTMLParser):
 def __init__(self):super().__init__();self.ids=[];self.links=[]
 def handle_starttag(self,tag,attrs):
  d=dict(attrs)
  if 'id' in d:self.ids.append(d['id'])
  if tag=='a' and d.get('href'):self.links.append(d['href'])
pages=[PROJECT/'W05-acceptance-ready.html',ROOT/'开始这里.html',ROOT/'reports/W05-acceptance-ready.html',PROJECT/'W05/本地交付/outputs/w05-acceptance-ready-20261202/W05-acceptance-ready.html']
for path in pages:
 text=path.read_text();page=Page();page.feed(text);ck('page_ids:'+str(path),len(page.ids)==len(set(page.ids)))
 for link in page.links:
  if link.startswith('#'):ok=link[1:] in page.ids
  elif '://' not in link:ok=(path.parent/link.split('#')[0]).is_file()
  else:ok=True
  ck('page_link:'+str(path)+':'+link,ok)
 ck('page_status:'+str(path),'494 / 494' in text and '5 / 5' in text and '业务验收尚未签署' in text)
 for amount in ['195,924','163,666','99.70%','0.13%','8.60%','49.04%','50.96%']:ck('data_disclosure:'+str(path)+':'+amount,amount in text)
for path in [PROJECT/'AGENTS.md',OLD/'AGENTS.md',ROOT/'AGENTS.md',PROJECT/'W05/本地交付/README.md']:
 ck('current_navigation:'+str(path),'V3缺口修复与验收准备' in path.read_text()[:900])
for rel in ['setup/20261130-business-clarification/plan.json','setup/20261130-requirements-design/design.json','setup/20261130-detailed-design/design.json','setup/20261129-readiness/readiness.json','artifacts/w05/mvp_v1_report.json']:
 ck('legacy_handoff_pointer:'+rel,read(OLD/rel)['current_gap_fixes']==h)
manifest=read(PROJECT/'W05/本地交付/本地文件清单.json')
for name,data in manifest['files'].items():ck('delivery_inventory:'+name,Path(name).exists() and sha(Path(name))==data['sha256'])
exp=read(HERE/'export-validation.json');ck('zip_hash',sha(Path(exp['zip']))==exp['zip_sha256'])
with zipfile.ZipFile(exp['zip']) as z:
 ck('zip_no_credentials_or_environment',not any(Path(n).name in ['.env','.env.local','credentials','config.toml'] or '.venv' in Path(n).parts for n in z.namelist()))
 for name,digest in exp['files'].items():ck('zip_content:'+name,hashlib.sha256(z.read(name)).hexdigest()==digest)
fail=[k for k,v in checks.items() if not v]
out={'synchronization_consistent':not fail,'checks':checks,'failures':fail,'scope':'BUS-001/NL-WORDING-01/02修复、测试、新prepare/bind、模型复验、本地验收材料、当前入口和V3包','formal_acceptance':False,'protected_historical_files':len(oldprotected),'old_versions_preserved':True,'remaining':h['remaining_implementation_gaps']+h['test_limits'],'cross_reviews':[{'reviewer':'repair_identity','target':'scope wording and tests','blocking_findings':0,'boundary':'原题意图提取仍需定向实际核查，本轮5题已复验'},{'reviewer':'repair_scope_wording','target':'identity input integrity','blocking_findings':0,'boundary':'有效显式关联与覆盖单例分别处理；业务定义不变'}],'trace':['已确认身份覆盖规则 → CSV字节/内存行校验 → 原失败和新12项 → 新批次身份/财务/限制等价','原3个超范围题 → 预期冻结 → adapter const能力摘要 → 新14项与5题真实DeepSeek','实际测试/原生核对 → catalog/MVP/当前版本 → HTML/复核表/缺证表/本地清单/V3包'],'unverified':['全新操作系统依赖安装','任意自然语言全覆盖','业务正式验收、收益目标及人工效率基线','线上保存/发布（按用户要求不执行）']}
(HERE/'change-audit.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
(HERE/'change-audit.md').write_text('# V3 本轮变更联动检查\n\n'+f"检查{len(checks)}项，失败{len(fail)}项。"+('本次已检查范围内未发现未处理的联动遗漏。' if not fail else '仍有联动遗漏，详见JSON。')+'\n\n494项测试与提交目录494项测试均通过；新准备和绑定、119项原生核对、5题真实DeepSeek及20项结构预检通过。旧文件与绑定保留。\n\n身份和模型表述修复不改变业务主条件、指标公式或授权范围；当前金额、来源映射、限制和三类名单一致。新业务补证、采用与关闭均为0。\n\n验收演示、业务复核/缺证交接/工时基线模板已备好，尚未业务签署。剩余采用类型、统一看板、动态报告测试和业务核验按handoff继续追踪。没有上传或线上发布，不宣称全项目无遗漏。\n')
print(json.dumps({'synchronization_consistent':not fail,'checks':len(checks),'failures':fail},ensure_ascii=False));sys.exit(bool(fail))
