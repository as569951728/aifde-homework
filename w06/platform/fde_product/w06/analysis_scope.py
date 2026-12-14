"""One current selection view for contract, validator, presentation and UI restore.

Original observations remain untouched in the Agent's audit/event history.
Earlier independent metric observations remain available; earlier member and
recommendation evidence must be reacquired after the latest selection.
"""
from copy import deepcopy
import re

def latest_cohort(observations):
    return next((o for o in reversed(observations) if o['name']=='member_cohort'),None)

def usable_cohort(observation):
    if observation is None:return False
    r=observation['result']
    return (r.get('status') in ('ok','partial') and isinstance(r.get('member_ids'),list)
            and ('result_scope' in r or r.get('presentation_scope')=='authorized_registration_review'))

def current_observations(observations):
    indices=[i for i,o in enumerate(observations) if o['name']=='member_cohort']
    if not indices:return observations
    last=indices[-1];latest=observations[last];usable=usable_cohort(latest)
    out=[]
    for i,o in enumerate(observations):
        if o['name']=='query_metrics' or i>=last and (usable or i==last):
            if i==last and not usable:
                # A failed/malformed result cannot authorize sets, rows or recommendations.
                o=deepcopy(o)
                o['result']={k:v for k,v in o['result'].items() if k in
                    ('status','code','reason','evidence_id','unsupported_conditions','supported_conditions')}
            out.append(o)
    return out

def unavailable_notice(observations):
    latest=latest_cohort(observations)
    if latest is None or usable_cohort(latest):return None
    r=latest['result']
    # Keep the established unsupported-condition explanation in the customer renderer.
    if r.get('status')=='unsupported' and r.get('code')=='CONDITION_NOT_SUPPORTED':return None
    code=r.get('code')
    code=code if isinstance(code,str) and re.fullmatch('[A-Z][A-Z0-9_]{0,99}',code) else 'COHORT_RESULT_UNAVAILABLE'
    return ('本轮最新圈选未成功（'+code+'），未取得可用名单。此前圈选及其会员详情、建议依据不作为此次圈选结果。'
            '本次不提供候选、条件待核、不推荐或注册门店未知对象清单；空数组不表示满足条件的人数为零。'
            '需先核对最新请求及其权限或结果完整性；未授权联系、分派或修改记录。')
