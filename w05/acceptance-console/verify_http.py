"""Read-only HTTP verification of the current console and recorded real executions."""
import json,urllib.request,urllib.error,os
from pathlib import Path
from data import catalog, ROOT,sha
BASE='http://127.0.0.1:8781'
checks={}
def request(path,body=None,headers=None):
    req=urllib.request.Request(BASE+path,data=json.dumps(body).encode() if body is not None else None,headers=headers or {})
    try:
        with urllib.request.urlopen(req,timeout=20) as r:return r.status,r.read()
    except urllib.error.HTTPError as e:return e.code,e.read()
def get(path):
    code,raw=request('/api'+path);assert code==200,(path,code);return json.loads(raw)
checks['spa_served']=request('/')[0]==200
boot=get('/bootstrap');checks['ten_cases']=len(boot['cases'])==10
checks['no_formal_signoff']=boot['totals']['business_signoff'] is False
checks['issue_total']=get('/issues')['total']==2350
checks['exact_issue_search']=get('/issues?keyword=TXN-001')['data'][0]['id']=='TXN-001'
checks['category_filter']=get('/issues?kind=%E9%9A%94%E7%A6%BB%E8%AE%A2%E5%8D%95')['total']==252
checks['pagination_different_pages']=get('/issues?current=1&pageSize=10')['data'][0]['id']!=get('/issues?current=2&pageSize=10')['data'][0]['id']
checks['absent_issue_not_fabricated']=request('/api/issues/DOES-NOT-EXIST')[0]==400
checks['missing_local_header_rejected']=request('/api/drafts',{})[0]==403
checks['foreign_origin_rejected']=request('/api/drafts',{}, {'X-FDE-Client':'acceptance-console','Origin':'https://example.invalid'})[0]==403
checks['foreign_host_rejected']=request('/api/bootstrap',headers={'Host':'example.invalid'})[0]==403
checks['unimplemented_case_not_claimed']=not get('/issues/TXN-032')['resolution']['implemented']
checks['original_reference_preserved']='第2851数据行' in get('/issues/TXN-001')['reference']
checks['draft_does_not_close_issue']=get('/issues/TXN-032')['state']=='pending_evidence'
for c in catalog():
 h=get('/historical/'+c['id']);checks['historical_label:'+c['id']]=bool(h['version'] and h['sha256'] and h['answer'])
runs=get('/runs');live=next(r for r in runs if r['case_id']=='B-1203' and r['state']=='completed');a=live['response'];cohort=next(o['result'] for o in a['observations'] if o['name']=='member_cohort')
network_failure=next(r for r in runs if r.get('error_code')=='MODEL_NETWORK_ERROR')
checks['network_error_is_failed']=network_failure['state']=='failed'
checks['network_error_original_response_retained']=network_failure['response']['result']['summary']=='MODEL_NETWORK_ERROR'
checks['network_error_actionable_message']='DeepSeek' in network_failure['error'] and '重跑' in network_failure['error']
case=next(c for c in catalog() if c['id']==network_failure['case_id'])
before_reviews=len(get('/reviews'))
checks['network_failure_cannot_pass']=request('/api/reviews',{'run_id':network_failure['id'],'decision':'通过','reviewer':'网络错误拦截测试','note':'此请求必须拒绝','checked':list(range(len(case['expected'])))},{'X-FDE-Client':'acceptance-console'})[0]==400
checks['rejected_pass_not_saved']=len(get('/reviews'))==before_reviews
checks['live_deepseek']=a['model_mode']=='live' and a['model_name'].startswith('deepseek')
checks['independent_candidate']=cohort['member_ids']==['U485c6c17e0d34702cba0c2ca']
checks['independent_amount']=cohort['members'][0]['metric_values']['net_sales_cents']==473756
checks['independent_recency']=cohort['members'][0]['dormant_days']==68
checks['gap_not_hidden']=cohort['review_totals']['unassigned_batch_gap_orders']==167
checks['unknown_stores_separate']=cohort['review_totals']['registration_unknown_separate']==2
checks['live_required_tools']={o['name'] for o in a['observations']}=={'member_cohort','get_member','member_relations','retrieve_knowledge'}
checks['live_validator']=a['result']['validation_passed'] is True
checks['live_still_incomplete']=a['result']['status']=='incomplete'
checks['live_suggestion_grounded']=len(a['result']['recommendations'])==1 and bool(a['result']['recommendations'][0]['knowledge_node_ids'])
l=get('/lab');checks['all_seven_synthetic_stages']=len(l['completed'])==7
checks['synthetic_reconciliation']=l['reconciliation']['passed'] is True
checks['synthetic_reopen_blocks_query']=l['reopened_query_blocked'] is True
checks['synthetic_no_course_case_changes']=l['real_cases_changed']==0
export=get('/export');serialized=json.dumps(export)
checks['no_credentials_in_export']=not any(k and k in serialized for k in [os.getenv('DEEPSEEK_API_KEY'),os.getenv('FDE_MODEL_KEY')])
checks['manual_review_not_business_signoff']=all(r['business_signoff'] is False for r in export['reviews'])
checks['saved_drafts_not_adopted']=all(r['adopted'] is False for r in export['drafts'])
report={'success':all(checks.values()),'checks':checks,'count':len(checks),'live_B_run_id':live['id'],'formal_acceptance':False}
Path('evidence/http-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps({'success':report['success'],'checks':len(checks),'failed':[k for k,v in checks.items() if not v]},ensure_ascii=False))
raise SystemExit(0 if report['success'] else 1)
