"""Generate the current local handoff from completed execution evidence."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter
from decimal import Decimal,ROUND_HALF_UP
from html import escape
import hashlib,json,shutil,csv
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
OLD=ROOT.with_name('实操工程');PROJECT=ROOT.parents[1]
read=lambda p:json.loads(p.read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
def backup(p):
 if p.exists():
  t=HERE/'before-delivery'/p.relative_to(PROJECT);t.parent.mkdir(parents=True,exist_ok=True)
  if not t.exists():shutil.copy2(p,t)
def pct(n,d):return str((Decimal(n)*100/Decimal(d)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))+'%'
run=read(HERE/'regression02/results.json');native=read(HERE/'native-validation.json');live=read(HERE/'nl-scope/evaluation.json')
assert run['success'] and native['success'] and live['success'],'VALIDATION_REQUIRED'
plan=read(HERE/'acceptance-plan.json');at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
h={'id':'W05-gap-fixes-acceptance-v3-20261202','at':at,'summary':f"V3三处缺口修复并复验；{run['tests_run']}项测试通过，新批次重建与5题DeepSeek验证通过；验收演示和缺证交接已备好，尚未业务签署。",'state':'technical_repair_verified_acceptance_review_prepared','runtime':str(ROOT),'prepared':'work/prepared-v3','home':'work/home-v3','tests_run':run['tests_run'],'failures':0,'errors':0,'skipped':0,'new_tests':26,'native_checks':len(native['checks']),'live_cases':live['case_count'],'formal_acceptance':False,'new_business_evidence':0,'adopted_cases':0,'closed_cases':0,'efficiency_baseline_started':False,'next':'按验收演示表与小林、老周集中复核；确认接收岗位、渠道、复核人和试记开始时间。正式报数、收益目标和验收授权转相应负责人；缺证按原问题号继续跟踪。','implementation_sha256':{n:sha(ROOT/n) for n in ['customer/w05/solution.py','customer/w05/agent_adapter_current.py']},'remaining_implementation_gaps':['迁移记录更正采用','缺来源账户恢复采用','其他备注/回访确认采用','跨类型父子问题关闭与跨运行统一看板'],'test_limits':['494是用例数，不是业务覆盖率或验收通过率','本轮未覆盖任意自然语言表述，固定摘要不独立证明意图提取完整','动态零分母/未计算/重叠人群的通用报告呈现仍未覆盖','复用本机已锁定依赖，不代表新操作系统安装']}
dump(HERE/'handoff.json',h)
cat=read(ROOT/'tests/w05/catalog.json');backup(ROOT/'tests/w05/catalog.json')
old_groups={g['file']:g for g in cat['groups']};old_cases={x['id']:x for x in cat['executable_cases']}
cat.update(version='w05-test-suite-v3-20261202.7',at=at,last_executed_run='setup/20261202-gap-fixes-acceptance/regression02/results.json',executed_count=run['tests_run'],passed=run['tests_run'],failed=0,errors=0,skipped=0,current_gap_fixes=h,known_failures=[],limits=h['test_limits'])
cat['groups']=[]
for file,digest in run['test_files'].items():
 rows=[x for x in run['cases'] if x['file']==file];g=dict(old_groups.get(file,{'name':{'tests/w05/test_identity_input_integrity.py':'异常原文输入完整性','tests/w05/test_agent_scope_followup.py':'超范围后续能力边界'}.get(file,file),'scope':'独立输入和预期，先红后绿；见对应测试源码'}))
 g.update(file=file,count=len(rows),passed=sum(x['result']=='passed' for x in rows),failed=sum(x['result']=='failed' for x in rows),sha256=digest);cat['groups'].append(g)
cat['executable_cases']=[]
for row in run['cases']:
 item=dict(old_cases.get(row['id'],{}));item.update(row,result=run['outcomes'][row['id']],input_and_expected_source=row['id']+' (independent fixture and assertions)',last_run=cat['last_executed_run'],source_sha256=run['test_files'][row['file']],business_acceptance=False);cat['executable_cases'].append(item)
dump(ROOT/'tests/w05/catalog.json',cat)
report=read(ROOT/'artifacts/w05/mvp_v1_report.json');backup(ROOT/'artifacts/w05/mvp_v1_report.json')
report.update(current_gap_fixes=h,current_runtime='W05/实操工程-v3',current_test_suite={'tests':run['tests_run'],'passed':run['tests_run'],'failed':0,'success':True,'evidence':cat['last_executed_run']},next=h['next'])
report['change_log'].append({'id':'V3-GAP-FIX','at':at,'changes':['BUS-001异常表实际字节与传入行一致性','NL-WORDING-01/02超范围能力摘要按程序约束','新增26测试及新批次/DeepSeek复验'],'business_rules_changed':False})
report['current_evidence']+=['setup/20261202-gap-fixes-acceptance/'+n for n in ['identity/results.json','scope/results.json','regression02/results.json','native-validation.json','nl-scope/evaluation.json','acceptance-plan.json','handoff.json']]
dump(ROOT/'artifacts/w05/mvp_v1_report.json',report)
css='''*{box-sizing:border-box}body{font:16px/1.65 system-ui,-apple-system,sans-serif;background:#f3f5f7;color:#172b3a;margin:0}main{max-width:1120px;margin:auto;padding:32px 24px}header,section{background:white;border:1px solid #dbe3e9;border-radius:14px;padding:24px;margin-bottom:20px}h1{font-size:30px;margin:6px 0}h2{font-size:22px;margin:0 0 14px}h3{font-size:18px}.tag{color:#176e57;font-weight:700}.notice{background:#fff4d5;padding:14px;border-left:4px solid #b57d00}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.card{background:#eef5f6;padding:18px;border-radius:10px}.big{font-size:30px;font-weight:700;display:block}table{border-collapse:collapse;width:100%;margin:14px 0}th,td{border-bottom:1px solid #dbe3e9;padding:12px;text-align:left;vertical-align:top}th{background:#edf2f6}small,.muted{color:#546776}a{color:#075eb0}code{overflow-wrap:anywhere}nav a{margin-right:18px}button{padding:8px 16px} @media(max-width:700px){.grid{grid-template-columns:1fr}main{padding:12px}section{padding:16px}table{font-size:14px;display:block;overflow-x:auto}}@media print{body{background:white}main{max-width:none;padding:0}section,header{break-inside:avoid;border-radius:0}button,nav{display:none}}'''
def table(head,rows):return '<table><thead><tr>'+''.join('<th>'+escape(x)+'</th>' for x in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(x)+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table>'
groups=table(['测试组','执行/通过','范围'],[(escape(g['name']),str(g['count'])+'/'+str(g['passed']),escape(g['scope'])) for g in cat['groups']])
quality=read(HERE/'source-quality-overview.json')
data=table(['总量与分母','分类数量与占比','如何理解'],[
 ['订单 <b>195,924 条</b>',f'合格 195,336（{pct(195336,195924)}）<br>隔离 252（{pct(252,195924)}）<br>完全重复 336（{pct(336,195924)}）','三类互斥，合计为原始订单总量。隔离不用于当前会员判断，原单原值保留。'],
 ['隔离仍按全部订单作分母',f'超额退款 84 / 195,924（{pct(84,195924)}）<br>缺来源账户 168 / 195,924（{pct(168,195924)}）','两类合计252条。不是84/252、168/252的隔离内部比例。'],
 ['来源账户 <b>163,666 个</b>',f'身份未决 12,001（{pct(12001,163666)}）<br>既有意愿问题涉及144（{pct(144,163666)}）<br>备注待核1,935（{pct(1935,163666)}）','CRM 119,754 ＋ POS 43,912。类别有重叠，三方面去重并集14,076，占8.60%；不是自然人数或错误率。'],
 ['当前主查询 <b>104 个财务对象</b>',f'候选51（{pct(51,104)}）<br>待核53（{pct(53,104)}）<br>不推荐0（{pct(0,104)}）','主查询：近12个月净消费≥3000元、最近有效购买距参考日满60天、短信渠道；另167笔无法归属订单单列。候选仍需业务复核。']])
scenarios=table(['编号 / 演示','核对标准','参与职责 / 当前状态'],[(escape(x['id']+' · '+x['title'])+'<p>'+escape(x['demonstration'])+'</p>',escape(x['expected']),escape(x['reviewer'])+'<p><b>'+escape(x['status'])+'</b></p>') for x in plan['scenarios']])
followup=table(['问题 / 现状','需要什么','由谁协调 / 关闭条件'],[(escape(x['issue_id'])+'<p>'+escape(x['current'])+'</p>',escape(x['needed']),escape(x['route'])+'<p>'+escape(x['release'])+'</p>') for x in plan['issue_followup']])
body=f'''<header><div class="tag">W05 · V3 · 本地验收准备</div><h1>缺口已修复，进入业务复核</h1><p>2026年12月2日。本轮技术修复与复验完成；业务验收尚未签署。</p><nav><a href="#progress">进度</a><a href="#data">数据影响</a><a href="#demo">怎么验收</a><a href="#followup">缺证怎么跟</a><a href="#tests">测试证据</a></nav></header>
<section id="progress"><h2>当前做到哪里</h2><div class="grid"><div class="card"><span class="big">{run['tests_run']} / {run['tests_run']}</span>测试通过 · 0跳过</div><div class="card"><span class="big">{len(native['checks'])}</span>新批次原生核对通过</div><div class="card"><span class="big">5 / 5</span>真实DeepSeek定向复验</div></div><p>BUS-001：异常记录与核验过的文件内容不一致时，不能用覆盖声明确认独立身份。NL-WORDING-01/02：超范围请求清楚说明能力边界，不承诺确认后自动执行尚未实现的组合。</p><p>原失败记录保留。新旧数据下，身份映射、金额、限制和主查询分组一致；本轮没有取得新增业务凭据，没有关闭缺证个案。</p><div class="notice">当前使用 <b>W05/实操工程-v3</b>，数据绑定 <code>work/home-v3</code>。旧实操工程和V1/V2包保留作历史版本。测试通过不等于业务验收通过。</div></section>
<section id="data"><h2>先看总量，再看存疑数据占比</h2>{data}<p>163,666个来源映射到87,822个财务对象：75,821个已核身份分组＋12,001个未决来源桶。未决桶保留财务，不算已验证自然人。隔离订单与来源账户比例不能相加。</p><p>订单按完整批次核；名单按当前条件核。167笔是当前查询相关的批次缺口，不计入104个对象的分母。已有问题没有新增材料时，仍保留待核。</p></section>
<section id="demo"><h2>集中验收演示与复核</h2><p>建议一次集中复核：小林看运营可用性，老周看来源、关联、隔离和补证交接。有权负责人另确认正式报数、收益目标、费用资源与验收签署。</p>{scenarios}<p>下表是演示计划，尚未预约、未代发消息，也未替业务签字。</p></section>
<section id="followup"><h2>缺证继续跟踪，不能因验收准备而消失</h2>{followup}<p><b>2350项核查事项</b>＝415项原问题＋1935项备注，不是去重人数。实际新增补证、采用、关闭均为0。收到材料后按问题号登记；每轮集中追踪记录缺什么、谁协调、下一次跟踪日期与证据位置，不用等待天数自动关闭。</p><p>“收到 → 复核通过 → 新批次采用 → 重算对账 → 业务复核后关闭”分别留证。对账不一致不能启用；重开保留旧事件，暂停对应采用运行。</p><h3>当前仍未实现的采用范围</h3><p>{escape('；'.join(h['remaining_implementation_gaps']))}。这些项目继续登记与待核；不能当作已经完成的全类型补证能力。是否作为本期验收条件，需业务在可用范围中明确。</p></section>
<section id="files"><h2>拿去复核的本地文件</h2><p><a href="W05/实操工程-v3/acceptance/business-review.csv">业务复核表</a>　<a href="W05/实操工程-v3/acceptance/issue-followup.csv">缺证交接表</a>　<a href="W05/实操工程-v3/acceptance/labor-baseline.csv">工时与质量基线表</a></p><p>CSV可用Excel打开。复核人、时间和结论均未代填。首轮拟记每周一拉名单；原CRM流程与新增POS/身份核对分开记录，人工复核计入人工时间，系统运行、等待补证、回访执行单列。不预设提升比例。</p><p>预约说明草稿：本次拟集中复核W05第一版结果、存疑数据影响、补证接收与试记安排。请小林按运营场景核对名单与建议，老周按具体问题核对来源与补证交接；正式报数和验收授权另请有权负责人参加或指定。时间由各方协调，当前未发出预约。</p></section>
<section id="tests"><h2>测试与使用入口</h2><p>原468项全部通过，新增26项针对本次修复；依赖仍复用本机锁定环境。57个设计场景沿原映射记录：组件证据、完整场景、未实现与业务待确认分别保留，不能把494换算成需求覆盖率。</p>{groups}<p><a href="W05/实操工程-v3/setup/20261202-gap-fixes-acceptance/regression02/results.json">完整测试结果</a> · <a href="W05/实操工程-v3/setup/20261202-gap-fixes-acceptance/native-validation.json">原生核对</a> · <a href="W05/实操工程-v3/setup/20261202-gap-fixes-acceptance/nl-scope/evaluation.json">DeepSeek复验</a></p><p>在V3目录运行：<code>.venv/bin/python tools/w05_deepseek.py run --home work/home-v3 --text '你的问题'</code>。密钥只读现有环境。</p><p class="muted">本轮未做全新操作系统安装、任意自然语言全覆盖、线上发布或正式业务签署。既有收益目标和工时基线仍待业务采集与确认。</p></section>'''
page='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>W05 V3 修复与验收准备</title><style>'+css+'</style></head><body><main>'+body+'</main></body></html>'
p=PROJECT/'W05-acceptance-ready.html';backup(p);p.write_text(page)
copy=PROJECT/'W05/本地交付/outputs/w05-acceptance-ready-20261202'/p.name;copy.parent.mkdir(parents=True,exist_ok=True)
# The companion copy uses project-relative links adjusted to its actual location.
copy.write_text(page.replace('href="W05/实操工程-v3/','href="../../../实操工程-v3/'))
(ROOT/'reports/W05-acceptance-ready.html').write_text(page.replace('href="W05/实操工程-v3/','href="../'))
summary='## 当前节点：V3缺口修复与验收准备（2026-12-02）\n\n'+h['summary']+'\n\n当前工程 `W05/实操工程-v3`；新prepare `work/prepared-v3`、新绑定 `work/home-v3`。旧 `W05/实操工程` 与V1/V2包冻结保留，不再作为当前修改入口。继续工作先读V3的AGENTS与本轮handoff。\n\n阅读 `W05-acceptance-ready.html`。'+h['next']+'\n\n本轮未完成的采用类型和通用报告测试继续列明，不代替业务确认。以下为历史记录，按各自版本解释。\n\n'
for p in [PROJECT/'AGENTS.md',OLD/'AGENTS.md']:
 backup(p);p.write_text(summary+p.read_text())
(ROOT/'AGENTS.md').write_text(summary+'用户要求先独立测试再实现；更新测试索引和真实执行证据；完成修改后检查上下游联动。保持原数据、旧批次、旧绑定与历史失败，不自动触达、发券或写回客户。DeepSeek为指定模型。\n\n基线规则与历史见 ../实操工程/AGENTS.md；当代代码用本目录，禁止修改新prepare依赖后继续冒用绑定。\n')
for p in [ROOT/'docs/w05/README.md',ROOT/'tests/w05/README.md']:
 backup(p);p.write_text(summary+p.read_text())
dump(PROJECT/'W05/当前版本.json',h)
dump(OLD/'setup/20261202-gap-fixes-acceptance/handoff.json',h)
banner='<section id="v3-current-status" style="padding:20px;background:#e6f4ed;border:2px solid #217653;margin:16px"><h2>当前：V3修复已完成，进入业务复核</h2><p>'+escape(h['summary'])+'</p><p><a href="LINK">打开当前验收准备页</a></p><p>下方保留前轮历史记录；当前代码、测试和新绑定在实操工程-v3。</p></section>'
for p in [PROJECT/'W05-test-review.html',PROJECT/'W05-test-suite.html',PROJECT/'W05-rebuild-validation.html',OLD/'开始这里.html',PROJECT/'tmp/W05-I1-review.html',PROJECT/'W05/本地交付/W05-I1-review.html']:
 if not p.exists():continue
 backup(p);text=p.read_text();import os,re
 link=os.path.relpath(PROJECT/'W05-acceptance-ready.html',p.parent)
 text=re.sub(r'(<body[^>]*>)',lambda m:m[1]+banner.replace('LINK',link),text,count=1)
 p.write_text(text)
(ROOT/'开始这里.html').write_text(page.replace('href="W05/实操工程-v3/','href="'))
for filename,folder in [('W05-test-review.html','w05-test-review-20261202'),('W05-test-suite.html','w05-test-suite-20261202'),('W05-rebuild-validation.html','w05-rebuild-validation-20261202')]:
 src=PROJECT/filename;dst=PROJECT/'W05/本地交付/outputs'/folder/filename
 if dst.exists():backup(dst);shutil.copy2(src,dst)
for p in [PROJECT/'W05/本地交付/README.md',OLD/'docs/w05/README.md']:
 backup(p);p.write_text(summary+p.read_text())
for rel in ['setup/20261130-business-clarification/plan.json','setup/20261130-requirements-design/design.json','setup/20261130-detailed-design/design.json','setup/20261129-readiness/readiness.json','artifacts/w05/mvp_v1_report.json']:
 p=OLD/rel;backup(p);d=read(p);d['current_gap_fixes']=h;d['next']=h['next'];dump(p,d)
print(json.dumps({'published':str(PROJECT/'W05-acceptance-ready.html'),'tests':run['tests_run'],'formal_acceptance':False},ensure_ascii=False))
