"""Refresh current status while retaining a single immutable pre-stage backup."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter
import json,shutil,hashlib,re,html
ROOT=Path(__file__).resolve().parents[2];PROJECT=ROOT.parents[1];HERE=Path(__file__).resolve().parent
LOCAL=PROJECT/'W05/本地交付/outputs/w05-course-validation-20261202';LOCAL.mkdir(parents=True,exist_ok=True)
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
backups=read(HERE/'delivery-before.json') if (HERE/'delivery-before.json').exists() else {}
def backup(p):
 if p.exists():
  key=str(p.relative_to(PROJECT));dest=HERE/'before'/key
  if key not in backups:
   dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest);backups[key]=sha(p)
def write(p,t):backup(p);p.write_text(t)
v=read(HERE/'case-validation.json');tests=read(HERE/'regression02/results.json')
assert v['success'] and tests['success'] and tests['tests_run']==392
at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat();export=read(HERE/'export-validation.json') if (HERE/'export-validation.json').exists() else None
summary='课程A—E逐题验证完成，DeepSeek使用完整课程公开合成数据；392项测试通过。两家门店、渠道限制、同会话切换、定义对照和边界均留有原始证据。'+('本地提交包已导出，公开自检通过。' if export else '正在整理本地提交包与公开自检。')+'业务补证及正式验收仍未完成。'
next_step='在新目录解压提交包，用同版课程原始数据完成全量重建复跑；之后准备业务验收演示和缺证交接。缺证按问题号继续追踪，收到材料后核依据、采用新批次、重算对账；无依据不关闭。'
h={'id':'w05-course-ae-20261202.1','at':at,'summary':summary,'next':next_step,'tests':392,'new_tests':13,'validation':'setup/20261202-course-ae/case-validation.json','test_validation':'setup/20261202-course-ae/regression02/results.json','course_A_E':'verified_on_public_synthetic_course_data','live_agent_cases':7,'model':'deepseek-flash','formal_acceptance':False,'actual_new_business_evidence':0,'actual_adopted_materials':0,'actual_cases_closed':0,'actual_contact_authorized':False,'export':export or {'status':'in_progress'},'full_rebuild_after_unpack':False,'implementation_sha256':{x:sha(ROOT/x) for x in ['customer/w05/agent_adapter_current.py','tools/w05_deepseek.py']},'unchanged_predecessor_adapter':'customer/w05/agent_adapter.py','local_only':True}
save(HERE/'handoff.json',h);save(HERE/'progress.json',h)
th={'tests':392,'passed':392,'failed':0,'skipped':0,'last_run':h['test_validation'],'catalog':'tests/w05/catalog.json','course_A_E':h['course_A_E'],'formal_acceptance':False}
save(HERE/'test-suite-handoff.json',th)
model=read(ROOT/'setup/20261202-rule-adoption-deepseek/model-backend.json');model.update(full_course_A_E_executed=True,course_data_origin='public_synthetic; task_book_line_692',current_adapter='customer/w05/agent_adapter_current.py',live_course_agent_cases=7,evidence=h['validation'])
save(HERE/'model-backend.json',model)
catalog_path=ROOT/'tests/w05/catalog.json';backup(catalog_path);catalog=read(catalog_path)
old_ids={c['id'] for c in catalog['executable_cases']};assert old_ids<={c['id'] for c in tests['cases']}
catalog.update(version='w05-test-suite-20261202.4',at=at,last_executed_run=h['test_validation'],executed_count=392,passed=392,failed=0,skipped=0)
groups={g['file']:g for g in catalog['groups']}
groups.update({'tests/w05/test_course_e_boundaries.py':{'name':'课程E边界','scope':'59/60/61天、退款/取消、参考日排除、弱线索与有效依据冲突'},'tests/w05/test_course_agent_facts.py':{'name':'课程Agent事实约束','scope':'扫描与未决分开、同快照详情/建议、原文冲突与真实补证事项'}})
catalog['groups']=[{**groups[f],'file':f,'count':n,'passed':n,'sha256':tests['test_files'][f]} for f,n in Counter(c['file'] for c in tests['cases']).items()]
catalog['executable_cases']=[{**c,'input_and_expected_source':c['id']+' (fixture setup and assertions)','last_run':h['test_validation'],'source_sha256':tests['test_files'][c['file']],'business_acceptance':False} for c in tests['cases']]
descriptions={'A':'同一会话旧指标→会员资料/关联；当前轮证据隔离','B':'1203店1候选及有据建议；1004店0候选，未知门店另列','C':'明确电话禁止、渠道范围待核；原文、渠道和等级冲突保留','D':'隔离客户副本冲突呈现变化进入prepare/bind；来源/金额/政策不变','E':'59/60/61等边界；52沉睡+69活跃=121未设间隔；46058购买财务实体'}
catalog['course_A_E']=[{'id':k,'status':'verified','scope':text,'evidence':h['validation'],'whole_course_acceptance':False} for k,text in descriptions.items()]
catalog['live_agent_evidence'].append(h['validation']) if h['validation'] not in catalog['live_agent_evidence'] else None
catalog['limits']=['392是代码测试数，不是业务覆盖率或验收百分比','课程A—E使用任务书说明的公开合成数据，不是生产客户名单','真实业务补证/采用/关闭0，精确自然人数与正式验收待核','解压后的全量重建复跑尚未完成；旧失败与网络错误保留']
save(catalog_path,catalog)
for rel in ['setup/20261130-business-clarification/plan.json','setup/20261130-requirements-design/design.json','setup/20261130-detailed-design/design.json','setup/20261129-readiness/readiness.json','artifacts/w05/mvp_v1_report.json']:
 p=ROOT/rel;backup(p);d=read(p);d.update(current_course_validation=h,current_model_backend=model,current_test_suite=th,next=next_step)
 if 'mvp_v1_report' in rel:
  d['current_evidence_metadata']=[x for x in d['current_evidence'] if isinstance(x,dict)] or d.get('current_evidence_metadata',[])
  d['current_evidence']=[x if isinstance(x,str) else x['path'] for x in d['current_evidence']]
  for e in [h['validation'],h['test_validation'],'setup/20261202-course-ae/expected-before-run.json','setup/20261202-course-ae/questions-before-run.json','setup/20261202-course-ae/D-run01/validation.json']:
   if e not in d['current_evidence']:d['current_evidence'].append(e)
  d['verification_cases']=[{'id':k,'inputs':{'questions':'setup/20261202-course-ae/questions-before-run.json','requests':'setup/20261202-course-ae/requests'},'expected_from_public_evidence':'setup/20261202-course-ae/expected-before-run.json; D-expectation-before-run.json','evidence_files':[h['validation']],'result':'verified','findings':text+'；业务验收未发生，失败/回归见本轮证据。'} for k,text in descriptions.items()]
  if not any(isinstance(x,dict) and x.get('stage')==h['id'] for x in d['change_log']):d['change_log'].append({'stage':h['id'],'at':at,'change':'A—E完整课程数据+DeepSeek验证；补13项测试，修复新版详情/建议未进入const约束以及隔离扫描表述遗漏；原规则/金额不变。','failures':'运行前独立预期保留；旧Agent错误调用、网络错误、自由文本新增待办及测试驱动API/措辞问题均留证并同题回归。'})
  if not any(x.get('stage')==h['id'] for x in d['time_log']):d['time_log'].append({'stage':h['id'],'start':read(HERE/'expected-before-run.json')['at'],'recorded_at':at,'kind':'AI辅助实现、工具执行及运行等待的墙钟区间','human_minutes':None,'note':'并行任务存在重叠，不折算人工工时；之前未记录的阅读/访谈/开发时间不补造，运营提效基线未启动。'})
  d['scope_and_evidence']['course_validation']=h
 save(p,d)
node='## 当前节点：课程A—E验证与本地交付（2026-12-02）\n\n'+summary+'\n\n'+next_step+'\n\n当前DeepSeek入口仍是`tools/w05_deepseek.py`，采用`agent_adapter_current.py`；旧适配器/绑定保留。任务书第692行明确课程公开合成数据，不能称生产数据验收。本轮原题、独立预期、两轮完整模型记录和网络重试在`setup/20261202-course-ae/`。\n\n阅读`W05-course-validation.html`。以下节点保留各自阶段状态。\n\n'
for p in [PROJECT/'AGENTS.md',ROOT/'AGENTS.md',ROOT/'docs/w05/README.md']:
 t=p.read_text();t=re.sub(r'当前379项通过[^\n]*','当前392项通过（本轮新增13）；课程A—E已完成公开合成数据验证，业务验收和解压后的全量重建仍待完成。',t,count=1)
 t=re.sub(r'## 当前节点：课程A—E验证与本地交付（2026-12-02）.*?(?=## 当前节点：)', '',t,flags=re.S)
 i=t.index('## 当前节点：');write(p,t[:i]+node+t[i:])
css='body{font:17px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:#172c3c;background:#eef3f5;margin:0}main{max-width:1060px;margin:auto;padding:36px 24px}section{background:white;border-radius:16px;padding:24px;margin:18px 0}h1{font-size:34px}h2{font-size:23px}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #dde5e8;padding:12px;text-align:left;vertical-align:top}.pill{padding:8px 14px;background:#d5eee7;border-radius:8px;display:inline-block}.muted{color:#546877}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.num{font-size:32px;font-weight:700}@media(max-width:650px){.grid{grid-template-columns:1fr}main{padding:16px}table{font-size:14px}}'
def page(title,content):return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>'+css+'</style><main><h1>'+title+'</h1>'+content+'</main></html>'
rows=''.join('<tr><td>'+k+'</td><td>'+text+'</td><td>已核对</td></tr>' for k,text in descriptions.items())
body='<p class="pill">2026-12-02 · 课程验证完成，业务验收待做</p><p>'+summary+'</p><section><h2>这次完成了什么</h2><div class="grid"><div><div class="num">392 / 392</div>代码测试通过</div><div><div class="num">A—E</div>五组课程检查完成</div><div><div class="num">0</div>新增业务补证采用</div></div><table><tr><th>组别</th><th>核对内容</th><th>状态</th></tr>'+rows+'</table></section><section><h2>名单如何理解</h2><p>全公司主场景共104个核对对象：51候选（49.04%）、53待核（50.96%）、0不推荐。另有167笔无法归属订单，单列为批次缺口，不折算成人数。门店1203有1候选；1004没有候选；两次查询都另列2个注册门店未知对象。</p><p>原始订单195,924条：正常计入195,336条（99.70%），隔离252条（0.13%），完全重复去重336条（0.17%）。隔离和去重不能相加当作存疑会员比例。</p><p>购买财务实体46,058个，包含已核统一会员与未决来源独立桶；不是精确自然人数。</p></section><section><h2>发现的问题与修复</h2><p>新版详情和建议此前未进入固定事实约束，模型可能新增并不存在的确认待办。本轮先补失败测试，再将同一查询/快照的事实与实际补证事项接入回答契约；旧适配器保留。隔离订单已扫描与归属仍未核清分开说明。</p><p>同会话曾发生多余圈选调用，一次指标查询发生网络错误，均保留并按原题回归。失败不按0处理，也不借历史数据冒充新结果。</p></section><section><h2>交付与下一步</h2><p>'+('本地ZIP已生成，公开checker通过；它只检查结构、一致性和可运行能力，不代替业务验收。' if export else '本地导出和公开checker正在执行，结果另留证。')+'</p><p>'+next_step+'</p><p>缺证继续隔离/待核、保留原文与来源；业务回填→收件复核→明确采用→新批次重算→对账后再记录结论。收到材料不等于问题关闭；已知禁止不自动解除。</p><p class="muted">课程公开合成数据；没有自动联系、发券、修改客户记录、线上上传或业务提效承诺。</p></section>'
for p in [PROJECT/'W05-course-validation.html',LOCAL/'W05-course-validation.html']:write(p,page('W05 · 课程验证与交付进度',body))
table=''.join('<tr><td>'+html.escape(g['name'])+'</td><td>'+str(g['count'])+'</td><td>'+html.escape(g['scope'])+'</td></tr>' for g in catalog['groups'])
testpage=page('W05 · 当前测试集','<p class="pill">392项全部通过 · 本轮新增13项</p><section><h2>代码测试</h2><table><tr><th>模块</th><th>数量</th><th>覆盖范围</th></tr>'+table+'</table></section><section><h2>课程A—E</h2><table>'+rows+'</table><p>代码测试数不是业务覆盖率。57项旧设计场景与8项采用设计的原预期保持，完整索引见工程 tests/w05/catalog.json。</p><p>本轮证据：setup/20261202-course-ae/。原失败记录保留，业务缺证与正式验收未清除。</p></section>')
for p in [PROJECT/'W05-test-suite.html',PROJECT/'W05/本地交付/outputs/w05-test-suite-20261202/W05-test-suite.html']:write(p,testpage)
p=ROOT/'tests/w05/README.md';t=p.read_text();t=t[:t.index('## 当前边界')]+'## 当前边界\n\n392项通过，新增6项课程E边界与7项新版Agent事实约束。完整课程A—E使用公开合成数据完成真实DeepSeek调用。证据`setup/20261202-course-ae/`；业务验收、真实补证、解压后全量重建仍待完成。\n';write(p,t)
for p in [ROOT/'开始这里.html',PROJECT/'tmp/W05-I1-review.html']:
 t=p.read_text();banner='<section class="section" id="course-validation-current"><span class="label">2026-12-02 · 当前节点</span><h2>课程A—E与392项测试已验证</h2><p>'+summary+'</p><p>阅读项目根目录W05-course-validation.html；'+next_step+'</p></section>'
 if 'id="course-validation-current"' in t:t=re.sub(r'<section class="section" id="course-validation-current">.*?</section>',banner,t,count=1,flags=re.S)
 else:
  i=re.search(r'<section\b',t).start();t=t[:i]+banner+t[i:]
 t=re.sub(r'<section class="section" id="test-suite-current">.*?</section>','<section class="section" id="test-suite-current"><h2>当前测试集：392项通过</h2><p>本轮新增13项，A—E原题验证已完成；业务验收与新目录重建另列。</p></section>',t,count=1,flags=re.S)
 for m in reversed(list(re.finditer(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>',t,re.S))):
  d=json.loads(m[1]);d.update(current_course_validation=h,current_test_suite=th,current_model_backend=model);t=t[:m.start(1)]+json.dumps(d,ensure_ascii=False,indent=2).replace('</','<\/')+t[m.end(1):]
 write(p,t)
p=ROOT/'setup/20261201-local-delivery/sync_local_delivery.py';t=p.read_text()
if "course_stage=ROOT/'setup/20261202-course-ae/handoff.json'" not in t:
 t=t.replace("save(HERE/'policy.json',policy)","course_stage=ROOT/'setup/20261202-course-ae/handoff.json'\nif course_stage.exists():\n h=json.loads(course_stage.read_text());policy['project_stage']=h['summary'];policy['current_course_validation']=str(course_stage.relative_to(ROOT))\nsave(HERE/'policy.json',policy)")
 # Prior launcher is intentionally superseded; verify archived bytes, not a fictional unchanged hash.
 t=t.replace("for rel,expected in h['implementation_sha256'].items():assert sha(ROOT/rel)==expected", "for rel,expected in h['implementation_sha256'].items():\n  source=(ROOT/'setup/20261202-course-ae/before/tools/w05_deepseek.py') if course_stage.exists() and rel=='tools/w05_deepseek.py' else ROOT/rel\n  assert sha(source)==expected")
 marker="save(DELIVERY/'本地文件清单.json',{'policy':policy,'files':checks})"
 insert="""if course_stage.exists():
 h=json.loads(course_stage.read_text())
 for rel,expected in h['implementation_sha256'].items():assert sha(ROOT/rel)==expected
 p=DELIVERY/'outputs/w05-course-validation-20261202/W05-course-validation.html'
 checks[str(p)]={'sha256':sha(p),'bytes':p.stat().st_size,'kind':'current_course_validation','not_uploaded':True}
 with (DELIVERY/'README.md').open('a') as f:f.write('\\n## 当前：课程A—E与392项测试\\n\\n- [W05-course-validation.html](outputs/w05-course-validation-20261202/W05-course-validation.html)：完整课程数据验证、失败回归与本地交付进度；业务验收未完成。\\n')
"""
 t=t.replace(marker,insert+marker);write(p,t)
p=PROJECT/'修订记录/变更影响检查/README.md';t=p.read_text();line='\n- 2026-12-02 W05课程A—E：392项测试与完整课程公开合成数据验证；新版Agent事实契约接续、旧规则/订单保持。见 [检查记录](../../W05/实操工程/setup/20261202-course-ae/change-audit.json)。\n'
if 'W05课程A—E：392项测试' not in t:write(p,t+line)
save(HERE/'delivery-before.json',backups)
print(json.dumps({'tests':392,'course_verified':True,'exported':bool(export),'backups':len(backups)},ensure_ascii=False))
