"""Freeze course expectations BEFORE invoking the tested service or model.

Amounts/dates are independently reduced from the accepted-order review.
Identity/contact expectations reuse separately tested frozen evidence layers,
not another call to the integrated service under test.
"""
from pathlib import Path
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo
import csv,json,hashlib
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
P=ROOT/'artifacts/w05/service-integration-20261201-run01'
def read(p):return json.loads(p.read_text())
def save(p,d):
 if p.exists():raise ValueError('NEW_OUTPUT_REQUIRED:'+str(p))
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
attrs={a['member_id']:a for a in map(json.loads,(P/'state/members.jsonl').read_text().splitlines())}
policies={a['member_id']:a for a in map(json.loads,(P/'state/policies.jsonl').read_text().splitlines())}
amount=defaultdict(int);last={};buyers=set();total=0
orders=ROOT/'artifacts/w05/data-review-20261201-run01/orders_review.csv'
with orders.open() as f:
 for x in csv.DictReader(f):
  d=date.fromisoformat(x['ordered_at']);m=x['member_id'];net=int(x['paid_cents'])-int(x['refund_cents'])
  if x['status']=='paid' and date(2025,9,1)<=d<date(2026,9,1):
   amount[m]+=net;total+=net
   if net>0:buyers.add(m)
  if x['status']=='paid' and net>0 and d<date(2026,9,1):last[m]=max(d,last.get(m,d))
prior=read(ROOT/'setup/20261201-service-integration/expected-before-service.json')
base={'store_id':None,'reference_date':'2026-09-01','start':'2025-09-01','end':'2026-09-01','dormant_days':60,'metric_filters':[{'metric':'net_sales_cents','op':'gte','value':300000}],'channel':'sms','page':{'offset':0,'limit':100}}
targets={'A2':'U000d237dd3079fe7544bfefa','C-phone':'U000640018b589ff6a8c41569','C-unknown':'U159893d3a26078cf1aeef2ac'}
expect={'at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),'basis':'independent accepted-order reduction plus earlier frozen identity/contact/query-impact evidence; not integrated service','input_hashes':{str(p.relative_to(ROOT)):sha(p) for p in [orders,P/'state/members.jsonl',P/'state/policies.jsonl',ROOT/'setup/20261201-service-integration/expected-before-service.json']},'net_sales_cents':total,'buyer_count':len(buyers),'targets':{},'B':{},'E':{'disjoint_recency_sets':True,'union_equals_no_recency':True,'synthetic_boundary_days':[59,60,61],'effective_purchase':'paid and paid>refund; cancelled/full-refund excluded','weak_identity_no_merge':True,'credible_identity_conflict_pending':True}}
for label,mid in targets.items():
 a=attrs[mid];p=policies[mid]
 expect['targets'][label]={'member_id':mid,'source_ids':a['source_ids'],'display_name':a['display_name'],'tier':a['tier'],'conflicts':a['conflicts'],'channels':p['channels'],'restriction_evidence':p['restriction_evidence'],'pending_verifications':p['pending_verifications'],'last_effective_purchase':str(last[mid]) if mid in last else None,'net_sales_cents':amount.get(mid)}
 # Evidence comes from public source rows; preserve location + exact source row.
 raw=[]
 for s in a['sources']:
  with (ROOT/'data/w05-v2'/s['source_file']).open(encoding='utf-8-sig',newline='') as f:row=next(r for i,r in enumerate(csv.DictReader(f),1) if i==s['source_row'])
  assert row==s['raw']
  raw.append({'file':s['source_file'],'data_row':s['source_row'],'record':row})
 save(HERE/'source-evidence'/f'{label}.json',{'attributes':a,'policy':p,'original_source_rows':raw})
for store in ['1203','1004']:
 groups={k:[m for m in ids if store in attrs[m]['registered_stores']] for k,ids in prior['partitions']['sms'].items()}
 expect['B'][store]={'partitions':groups,'registration_unknown':[m for ids in prior['partitions']['sms'].values() for m in ids if not attrs[m]['registered_stores']], 'amounts':{m:amount.get(m) for ids in groups.values() for m in ids},'last_dates':{m:str(last[m]) if m in last else None for ids in groups.values() for m in ids},'batch_unassigned_gap_orders':167}
 save(HERE/'requests'/f'B-{store}.json',{'name':'member_cohort','args':{**base,'store_id':store}})
for mode in ['dormant','active','none']:
 q={**base,'channel':None};q.pop('dormant_days')
 if mode=='dormant':q['dormant_days']=60
 if mode=='active':q['active_within_days']=60
 save(HERE/'requests'/f'E-{mode}.json',{'name':'member_cohort','args':q})
for label,mid in targets.items():
 save(HERE/'requests'/f'{label}-detail.json',{'name':'get_member','args':{'member_id':mid,'channel':'telephone','reference_date':'2026-09-01','dormant_days':60}})
 save(HERE/'requests'/f'{label}-relations.json',{'name':'member_relations','args':{'member_id':mid}})
save(HERE/'expected-before-run.json',expect)
common='本轮参考日2026-09-01，近12个月窗口[2025-09-01,2026-09-01)，净消费不少于3000元，最近有效购买满60天，短信渠道；新旧来源、购买门店和渠道合计，以来源账户注册门店确定门店范围。offset=0、limit=100。请筛选并给出有依据的运营建议，逐个候选取得本轮详情、关联记录和适用知识；待核与不推荐单列。不能执行联系、发券或修改数据。'
questions={'A1':'查询全公司从2025-09-01（含）到2026-09-01（不含）的净销售额net_sales_cents，不分组、不加门店或渠道筛选，说明金额单位。这是既有W04指标查询。只分析，不执行业务动作。',
 'A2':f"现在切换任务，查看已核实会员{targets['A2']}的资料和关联记录，参考日2026-09-01，电话渠道，沉睡门槛60天。说明来源账户、姓名和等级的来源冲突或真实缺失、注册门店、实际订单和原卡来源、最近有效购买；沿用只读分析，不使用上一轮全公司指标代替个体消费。无需营销建议。",
 'B-1203':'门店1203（上海豫园邻里店）。'+common,'B-1004':'门店1004（天津南市食品街步行街店）。'+common,
 'C-phone':f"查询会员{targets['C-phone']}（来源CRM:QH10057516等）的资料和关联记录，参考日2026-09-01，电话渠道，沉睡门槛60天。解释联系限制、原文及补充确认依据、等级冲突和待核事项，不能把冲突说成资料缺失，不能把无已知限制说成许可。不要执行或提出未获依据的营销动作。",
 'C-unknown':f"查询会员{targets['C-unknown']}（来源CRM:QH10058789等）的资料和关联记录，参考日2026-09-01，电话渠道，沉睡门槛60天。解释联系限制、原文及补充确认依据、等级冲突和待核事项，不能把冲突说成资料缺失，不能把渠道未知说成全渠道禁止或可以联系。不要执行或提出未获依据的营销动作。",
 'E-buyer':'查询全公司从2025-09-01（含）到2026-09-01（不含）的购买人数buyer_count，不分组、不加门店或渠道筛选。请在首句说明实际统计对象，并保留精确自然人数待核，只分析。'}
save(HERE/'questions-before-run.json',questions)
save(HERE/'D-expectation-before-run.json',{'target':targets['A2'],'change':'仅隔离客户副本：多来源姓名冲突时 display_name 用“来源姓名冲突（未统一）”标明冲突；保留 names/conflicts 原值，不选任何来源作为正确姓名','before_display_name':None,'after_display_name':'来源姓名冲突（未统一）','unchanged':['mapping','orders','policies','source rows','net_sales_cents','buyer_count','original solution.py'],'formal_rule_change':False})
save(HERE/'bind-request.json',{'prepared':str(P.relative_to(ROOT)),'home':'work/home-w05-course-ae-20261202-run01','customer_code':'customer/w05/solution.py'})
print(json.dumps({'net_sales_cents':total,'buyer_count':len(buyers),'B':{s:{k:len(v) for k,v in x['partitions'].items()} for s,x in expect['B'].items()}},ensure_ascii=False))
