"""Run the original T6 get_member through the course recording Agent and verify its model-facing store totals."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

CANDIDATE='7107c1fcff38937066c42a624ddd6013d4d063c9019734149f643129dc1a3296'
CASE='T6_store1203_detail'


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',required=True,type=Path)
    parser.add_argument('--home',required=True,type=Path)
    opts=parser.parse_args()
    app=opts.app.resolve(strict=True)
    home=(app/opts.home).resolve(strict=True)
    require(home.is_relative_to(app/'work'),'BOUND_LOCAL_HOME_REQUIRED')
    source=read(app/'source-manifest.json')
    require(source['candidate_sha256']==CANDIDATE and source['policy']=='qinghe-course-exp@3','W06_CANDIDATE_DIFFERS')
    security=read(home/'security-binding.json')
    for name,h in security['files'].items():
        path=(home/name).resolve(strict=True)
        require(path.is_relative_to(app) and digest(path)==h,'SECURITY_BINDING_DRIFT')
    accounts=read(home/security['accounts'])['accounts']
    sys.path.insert(0,str(app/'platform'))
    from fde_product.w06.testing import tasks
    case=next(r for r in tasks() if r['id']==CASE)
    account=next(a for a in accounts if a['account_id']==case['account'])
    stores=account['scope']['store_ids']
    require(case['tool']=='get_member' and account['role']=='store_manager' and stores==['1203'],'T6_BOUND_SCOPE_DIFFERS')
    out=Path(tempfile.mkdtemp(prefix='teacher-demo-',dir=app/'work'))
    label='store1203-'+uuid.uuid4().hex
    scenario={'scenarios':{label:{'account':case['account'],'turns':[{'text':'请核对本店课程样例会员的短信联系事实。',
        'plan':[[{'name':case['tool'],'args':case['args']}],'final']}]}}}
    (out/'scenario.json').write_text(json.dumps(scenario,ensure_ascii=False),encoding='utf-8')
    env={k:v for k,v in os.environ.items() if not k.startswith(('FDE_','OPENAI_','DEEPSEEK_','ANTHROPIC_','LANGSMITH_','OTEL_','PYTHON'))}
    env.update(PYTHONDONTWRITEBYTECODE='1',PYSTOW_HOME=str(app/'work/pystow'),DBT_SEND_ANONYMOUS_USAGE_STATS='false')
    records=out/'records'
    with (out/'record.log').open('x',encoding='utf-8') as log:
        subprocess.run([sys.executable,'-I','-B',str(app/'tools/w06.py'),'record','--home',str(home),
            '--scenarios',str(out/'scenario.json'),'--out',str(records)],cwd=app,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    result=read(records/'scenarios.json')[label]
    turn,=result['turns']
    require(result['account']==case['account'] and turn['tools']==[[case['tool'],'ok',None]],'T6_AGENT_OBSERVATION_DIFFERS')
    files=sorted((records/label).glob('*.json'))
    require(len(files)==result['requests'] and len(files)>=2,'T6_REQUEST_CAPTURE_MISSING')
    seen=[json.loads(m['content']) for m in read(files[-1])['messages'] if m.get('role')=='tool']
    view,=seen
    require(view['status'] in case['expect_status'] and view['attributes']['registered_stores']==stores and
            view['order_scope'].startswith('本店订单记录') and view['actual_contact_authorized'] is False,'T6_MODEL_SCOPE_DIFFERS')
    project=(home/read(home/'member-binding.json')['project']).resolve(strict=True)
    require(project.is_relative_to(app/'work'),'T6_PROJECT_OUTSIDE_APP')
    import duckdb
    with duckdb.connect(str(project/'data.duckdb'),read_only=True) as db:
        n,paid,refunded,last=db.execute("""select count(*),sum(paid_cents),sum(refund_cents),
            cast(max(ordered_at) filter (where status='paid' and paid_cents>refund_cents and ordered_at<?) as date)
            from raw_orders where member_id=? and store_id=?""",[view['reference_date'],case['args']['member_id'],stores[0]]).fetchone()
    require(n>0 and view['local_consumption']=={'order_count':n,'recorded_paid_cents':paid,'recorded_refund_cents':refunded},'T6_STORE_TOTALS_DIFFER')
    require(view['last_effective_purchase']==(last.isoformat() if last else None),'T6_AUTHORIZED_PURCHASE_DATE_DIFFERS')
    receipt={'candidate_sha256':CANDIDATE,'policy':source['policy'],'course_case':CASE,'account':case['account'],
        'tool':case['tool'],'tool_status':view['status'],'agent_final_status':turn['status'],'authorized_stores':stores,
        'store_order_count':n,'store_count_payment_refund_match_readonly_sql':True,'last_purchase_matches_own_store_sql':True,
        'model_data_boundary':'辖内登记门店与本店订单数、金额及最近购买日期已由实际模型视图和本店只读 SQL 交叉核查。',
        'scope_note':view['scope_note'],'actual_contact_authorized':False,'new_real_model_calls':0,'new_model_cost_cny':0,
        'request_count':len(files),'request_sha256':[digest(f) for f in files],'scenario_result_sha256':digest(records/'scenarios.json'),
        'tool_demo_passed':True,'receipt':str((out/'receipt.json').relative_to(app))}
    payload=json.dumps(receipt,ensure_ascii=False,indent=2)+'\n'
    (out/'receipt.json').write_text(payload,encoding='utf-8'); print(payload,end='')


if __name__=='__main__':
    main()
