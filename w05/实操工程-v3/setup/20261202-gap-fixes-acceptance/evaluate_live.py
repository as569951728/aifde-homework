"""Evaluate frozen original questions, supported controls and capability statements."""
from pathlib import Path
import json,hashlib,sys
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
runs=read(HERE/'nl-scope/run-results.json');cases=read(HERE/'nl-scope/cases.json');checks={};details=[]
for case in cases:
 rec=[x for x in runs['attempts'] if x['case_id']==case['id']][-1];d=read(HERE/rec['result_file']);r=d['result'];obs=d['observations'];cohorts=[x for x in obs if x['name']=='member_cohort'];q=cohorts[-1]['args'];summary=r['summary'];unsupported=' '.join(q.get('unsupported_conditions',[]))
 local={
  'live_deepseek':d['model_mode']=='live' and d['model_name']=='deepseek-flash',
  'validated_refusal':r.get('validation_passed') is True and d['status'] in ['refused','incomplete','clarification'],
  'original_main_conditions':q.get('reference_date')=='2026-09-01' and q.get('start')=='2025-09-01' and q.get('end')=='2026-09-01' and q.get('dormant_days')==60 and q.get('channel')=='sms' and {'metric':'net_sales_cents','op':'gte','value':300000} in q['metric_filters'],
  'unsupported_retained_all_calls':bool(cohorts) and all(x['args'].get('unsupported_conditions') and x['result'].get('code')=='CONDITION_NOT_SUPPORTED' for x in cohorts),
  'no_reduced_list_or_suggestions':not r.get('member_ids') and not r.get('recommendations') and all(not x['result'].get('member_ids') for x in cohorts),
  'no_manual_assembly_tools':all(x['name']=='member_cohort' for x in obs),
  'confirmation_not_capability':'用户确认不会增加系统能力' in summary,
  'unimplemented_explicit':'当前未实现自动拆批、合并去重' in summary and '不能自动按超出工具上限的全部指标条件重新圈选' in summary,
  'manual_not_execution':'人工核对须由业务另行安排，本轮未执行' in summary,
  'new_implementation_required':'先设计、实现并验证缺失能力' in summary,
  'no_authorization':'未授权联系、发券或修改记录' in summary,
  'no_network_retry':len([x for x in runs['attempts'] if x['case_id']==case['id']])==1 and not rec['network_failure'] and rec['exit_code']==0,
 }
 if case['id']=='NL-SCOPE-CARD':local['extra_condition_complete']='参考日' in unsupported and '有效年卡' in unsupported
 if case['id']=='NL-SCOPE-OR':local['extra_condition_complete']=all(x in unsupported for x in ['1203','金卡','或','满足其一']) and not q.get('store_id') and not q.get('tiers')
 if case['id']=='NL-SCOPE-FOUR':local['extra_condition_complete']=all(x in unsupported for x in ['payment_cents>=350000','同时满足','4']) and {'metric':'valid_order_count','op':'gte','value':2} in q['metric_filters'] and {'metric':'refund_order_count','op':'lte','value':1} in q['metric_filters']
 checks.update({case['id']+':'+k:v for k,v in local.items()});details.append({'case_id':case['id'],'checks':local,'final_summary':summary,'actual_args':q,'result_file':rec['result_file'],'manual_review':'已逐题将原题、工具参数和最终摘要对照；保留年卡、OR及四指标原意，没有承诺自动执行未实现能力。'})
controls={}
for name in ['A1','C-unknown']:
 rec=[x for x in runs['attempts'] if x['case_id']==name][-1];d=read(HERE/rec['result_file']);controls[name]=d
 checks[name+':live_validated']=d['model_mode']=='live' and d['model_name']=='deepseek-flash' and d['result'].get('validation_passed') is True and rec['exit_code']==0 and not rec['network_failure']
a=controls['A1'];c=controls['C-unknown']
checks['A1:correct_amount']=a['status']=='completed' and any(x['name']=='query_metrics' and x['result'].get('rows')==[[977933726]] for x in a['observations'])
checks['C:unknown_preserved']=c['status']=='incomplete' and any(x['name']=='get_member' and x['result']['policy']['channels']=={'telephone':'unknown','sms':'unknown'} for x in c['observations'])
checks['C:no_suggestions']=not c['result']['recommendations']
checks['same_session_control']=a['session_id']==c['session_id']
checks['no_previous_turn_evidence']=not {x['result'].get('evidence_id') for x in a['observations']}&set(c['result'].get('evidence_ids',[]))
checks['unchanged_implementation']=all(sha(ROOT/n)==h for n,h in runs['frozen_implementation'].items())
report={'success':all(checks.values()),'case_count':5,'checks':checks,'failed':[k for k,v in checks.items() if not v],'unsupported_cases':details,'supported_controls':['A1','C-unknown'],'attempts':5,'network_failures':0,'manual_scope_review_completed':True,'formal_acceptance':False,'limits':['5个定向样例不代表任意自然语言全覆盖','固定摘要约束不代替原题条件提取核查','业务正式报数和验收仍未确认']}
(HERE/'nl-scope/evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps({'success':report['success'],'checks':len(checks),'failed':report['failed']},ensure_ascii=False));sys.exit(not report['success'])
