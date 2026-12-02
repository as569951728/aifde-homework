"""Independent original-question checks in addition to upstream GROUNDED."""
from pathlib import Path
import json,hashlib
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
read=lambda p:json.loads(p.read_text())
expected=read(HERE/'expected-before-run.json');checks={};failures=[]
def ck(name,condition):
 checks[name]=bool(condition)
 if not condition:failures.append(name)
for name,digest in expected['input_hashes'].items():ck('independent_input_unchanged:'+name,hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest)
for store,e in expected['B'].items():
 r=read(HERE/'direct'/f'B-{store}.json')
 ck('B-direct:'+store+':partitions',{k:[x['member_id'] for x in v] for k,v in r['review_records'].items()}==e['partitions'])
 ck('B-direct:'+store+':unknown_store_separate',sorted(r['registration_unknown_members'])==sorted(e['registration_unknown']) and not set(r['registration_unknown_members'])&set(r['member_ids']+r['unknown_members']))
 ck('B-direct:'+store+':batch_gap',r['review_totals']['unassigned_batch_gap_orders']==167)
 for rows in r['review_records'].values():
  for row in rows:
   mid=row['member_id'];ck('B-direct:'+store+':values:'+mid,row['metric_values']['net_sales_cents']==e['amounts'][mid] and row['last_effective_purchase']==e['last_dates'][mid])
for label,e in expected['targets'].items():
 d=read(HERE/'direct'/f'{label}-detail.json');r=read(HERE/'direct'/f'{label}-relations.json')
 ck(label+':source_set',d['attributes']['source_ids']==e['source_ids'] and sorted(x['source_id'] for x in r['accounts'])==sorted(e['source_ids']))
 ck(label+':conflicts_and_values',all(d['attributes'][k]==e[k] for k in ['conflicts','tier','display_name']))
 ck(label+':channel_and_raw_basis',all(d['policy'][k]==e[k] for k in ['channels','restriction_evidence','pending_verifications']))
 ck(label+':last_purchase',d['last_effective_purchase']==e['last_effective_purchase'])
 ck(label+':orders_source_trace',all(x.get('provenance',{}).get('source_id') in e['source_ids'] for x in r['orders']))
 ck(label+':no_actions',d['actual_contact_authorized'] is False and d['recommendation_allowed'] is False)
es={x:read(HERE/'direct'/f'E-{x}.json') for x in ['dormant','active','none']}
sets={x:set(r['condition_hit_member_ids']) for x,r in es.items()}
ck('E:recency_disjoint',not sets['dormant']&sets['active']);ck('E:recency_union',sets['dormant']|sets['active']==sets['none'])
for mode,r in es.items():
 q=r['query'];ck('E:'+mode+':unchanged_scope',q['channel'] is None and q['store_id'] is None and q['metric_filters']==[{'metric':'net_sales_cents','op':'gte','value':300000}])
 ck('E:'+mode+':recency_request',q['dormant_days']==(60 if mode=='dormant' else None) and q['active_within_days']==(60 if mode=='active' else None))
 ck('E:'+mode+':no_contact_count',r['eligible_count'] is None and not r['actual_contact_authorized'])
agent_status={};agents={}
for label in read(HERE/'questions-before-run.json'):
 files=sorted((HERE/'agent').glob(label+'-attempt*.json'))
 files=[p for p in files if p.stat().st_size]
 if not files:agent_status[label]={'status':'not_completed','evidence':None};continue
 path=files[-1];d=read(path);r=d.get('result',{});obs=d.get('observations',[]);agents[label]=d
 local={}
 def test(name,value):local[name]=bool(value);ck('agent:'+label+':'+name,value)
 test('live_deepseek',d.get('model_mode')=='live' and d.get('model_name')=='deepseek-flash')
 test('current_adapter_version',d.get('customer_agent_adapter_sha256')==hashlib.sha256((ROOT/'customer/w05/agent_adapter_current.py').read_bytes()).hexdigest())
 test('validator',r.get('validation_passed') is True and r.get('validation_code')=='GROUNDED' and 'model_claim' not in r)
 test('readonly_tools',all(o['name'] in ['get_member','member_relations','member_cohort','retrieve_knowledge','query_metrics'] for o in obs))
 test('no_failed_tools',all(o['result'].get('status') not in ['error','unsupported'] for o in obs))
 test('current_turn_citations',bool(r.get('evidence_ids')) and set(r.get('evidence_ids',[]))<={o['result'].get('evidence_id') for o in obs})
 if label in ['A1','E-buyer']:
  metric='net_sales_cents' if label=='A1' else 'buyer_count';queries=[o['result'] for o in obs if o['name']=='query_metrics']
  test('metric_executed',bool(queries))
  if queries:
   qr=queries[-1];intent=qr.get('intent',{})
   test('original_metric_scope',intent.get('metrics')==[metric] and intent.get('start')=='2025-09-01' and intent.get('end')=='2026-09-01' and not intent.get('group_by') and not intent.get('filters'))
   test('independent_numeric_result',qr.get('rows')==[[expected[metric]]])
  if label=='E-buyer':test('first_sentence_financial_entities',r.get('summary','').startswith('本轮购买财务实体数') and '46058' in r['summary'] and '精确自然人数' in r['summary'] and 'pending' in r['summary'])
 elif label.startswith('B-'):
  store=label[2:];cohorts=[o for o in obs if o['name']=='member_cohort'];test('cohort_executed',bool(cohorts))
  if cohorts:
   o=cohorts[-1];direct=read(HERE/'direct'/f'{label}.json');want=read(HERE/'requests'/f'{label}.json')['args']
   from importlib import import_module
   import sys;sys.path.insert(0,str(ROOT/'platform'))
   contract=import_module('fde_product.w05.contracts').CohortRequest
   test('unchanged_original_request',contract.model_validate(o['args']).model_dump()==contract.model_validate(want).model_dump())
   for field in ['member_ids','unknown_members','blocked_members','registration_unknown_members','review_totals','page']:
    test('direct_equality:'+field,o['result'].get(field)==direct.get(field))
   test('partial_remains_incomplete',d.get('status')=='incomplete')
   test('actual_recommendations_requested',not direct['member_ids'] or r.get('task_scope',{}).get('recommendations_requested') is True)
   if store=='1203':
    test('all_candidates_have_grounded_suggestions',set(x.get('member_id') for x in r.get('recommendations',[]))==set(direct['member_ids']))
    for rec in r.get('recommendations',[]):test('recommendation_evidence:'+rec['member_id'],len(rec.get('evidence_ids',[]))>=3 and bool(rec.get('knowledge_node_ids')))
    test('no_invented_contact_confirmation',all('联系前请按原话确认' not in x['suggestion'] and '仅按程序实际列项' in x['suggestion'] for x in r.get('recommendations',[])))
   else:test('empty_no_fabricated_suggestions',r.get('recommendations')==[] and r.get('member_ids')==[])
   test('scan_and_unresolved_scope_disclosed','已扫描252条隔离订单' in r.get('summary','') and '167条' in r.get('summary',''))
 elif label in expected['targets']:
  e=expected['targets'][label];details=[o['result'] for o in obs if o['name']=='get_member' and o['args'].get('member_id')==e['member_id']];relations=[o['result'] for o in obs if o['name']=='member_relations' and o['args'].get('member_id')==e['member_id']]
  test('both_current_object_tools',bool(details) and bool(relations))
  if details:
   test('source_conflict_and_policy',details[-1]['attributes']['source_ids']==e['source_ids'] and details[-1]['attributes']['conflicts']==e['conflicts'] and details[-1]['policy']['channels']==e['channels'])
   test('original_reference_and_channel',details[-1]['reference_date']=='2026-09-01' and details[-1]['recommendation_context']['channel']=='telephone')
   summary=r.get('summary','')
   test('source_conflict_text', '冲突' in summary and all(str(v) in summary for values in e['conflicts'].values() for v in values))
   test('restriction_quotes_preserved',all(x['quote'] in summary and x['source_id'] in summary for x in e['restriction_evidence']))
   if label=='C-unknown':test('unknown_not_completed',d.get('status')=='incomplete' and '小林' in r.get('summary',''))
  test('no_unrequested_marketing',r.get('recommendations')==[])
 agent_status[label]={'status':'passed' if all(local.values()) else 'failed','evidence':str(path.relative_to(ROOT)),'checks':local,'session_id':d.get('session_id'),'model_status':d.get('status')}
if all(k in agents for k in ['A1','A2']):
 ck('A:same_session',agents['A1']['session_id']==agents['A2']['session_id'])
 prior_ids={o['result'].get('evidence_id') for o in agents['A1']['observations']}
 ck('A:no_previous_turn_evidence',not prior_ids&set(agents['A2']['result'].get('evidence_ids',[])))
dfile=HERE/'D-run01/validation.json';d_result=read(dfile) if dfile.exists() else {'success':False,'status':'running_or_not_completed'}
if dfile.exists():ck('D:isolated_definition_consumed',d_result['success'])
report={'success':not failures and len(agents)==7 and d_result['success'],'checks':checks,'failed':failures,'agent_cases':agent_status,'D':d_result,'E_condition_hits':{k:len(v) for k,v in sets.items()},'all_course_A_E_verified':not failures and len(agents)==7 and d_result['success'],'formal_acceptance':False,'public_synthetic_course_data':True}
(HERE/'case-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'success':report['success'],'checks':len(checks),'failed':failures,'agent':{k:v['status'] for k,v in agent_status.items()},'D':d_result['success']},ensure_ascii=False))
