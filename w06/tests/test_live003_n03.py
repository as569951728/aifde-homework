"""N03: last selection must govern final facts, sets and evidence together."""
from copy import deepcopy
import json
import pytest
from jsonschema import validate, ValidationError
from test_live002_003 import observations,agent,UNKNOWN,PRESENT

def draft(a,obs):
    schema=a.build_final_contract(obs);value={}
    for key in schema['required']:
        p=schema['properties'][key]
        if 'const' in p:value[key]=deepcopy(p['const'])
        elif key=='status':value[key]='incomplete'
        elif key=='evidence_ids':value[key]=deepcopy(p['items']['enum'])
        elif key=='task_scope':value[key]={'recommendations_requested':False,'statement':'只核名单'}
        elif p.get('type')=='array':value[key]=[]
        else:raise AssertionError(key)
    return schema,value

@pytest.mark.parametrize('code',['MEMBER_TOOL_CONTRACT_FAILED','POLICY_REVIEW_REQUIRED','SCOPE_DENIED','TOOL_DENIED'])
def test_failed_latest_never_revives_any_old_set_or_summary(code):
    old=observations();old[0]['result'].update(evidence_id='old',member_ids=['Uold_candidate'],unknown_members=['Uold_pending'],blocked_members=['Uold_blocked'],unresolved_sources=['SRC:old'])
    failed={'name':'member_cohort','args':{},'result':{'status':'error','code':code,'reason':'最新请求失败','evidence_id':'latest'}}
    obs=old+[failed];original=deepcopy(obs);a=agent();schema,value=draft(a,obs)
    validate(value,schema)
    assert a.validate_final_answer(value,obs)==(True,'GROUNDED')
    assert obs==original
    for mid in UNKNOWN+['Uold_candidate','Uold_pending','Uold_blocked','SRC:old']:
        assert mid not in json.dumps(schema,ensure_ascii=False)
        assert mid not in json.dumps(value,ensure_ascii=False)
    assert code in value['summary'] and '未取得可用名单' in value['summary']
    assert 'old' not in value['evidence_ids'] and 'latest' in value['evidence_ids']
    assert value['status']=='incomplete'
    for key in ['member_ids','unknown_member_ids','blocked_member_ids','unresolved_source_ids','registration_unknown_members','recommendations','non_recommendations']:
        assert value.get(key,[])==[]
        bad=deepcopy(value);bad[key]=['stale']
        with pytest.raises(ValidationError):validate(bad,schema)
        assert not a.validate_final_answer(bad,obs)[0]
    completed={**value,'status':'completed'}
    with pytest.raises(ValidationError):validate(completed,schema)
    assert not a.validate_final_answer(completed,obs)[0]
    bad={**value,'evidence_ids':['old','latest']}
    assert not a.validate_final_answer(bad,obs)[0]

@pytest.mark.parametrize('branch',['empty','absent','missing_member_ids','no_result_scope'])
def test_latest_missing_or_empty_collection_never_falls_back(branch):
    old=observations();old[0]['result']['evidence_id']='old'
    last=deepcopy(observations([])[0]);last['result']['evidence_id']='latest'
    if branch=='absent':last['result'].pop('registration_unknown_members')
    if branch=='missing_member_ids':last['result'].pop('member_ids')
    if branch=='no_result_scope':last['result'].pop('result_scope')
    obs=old+[last];schema,value=draft(agent(),obs)
    assert not any(mid in json.dumps([schema,value],ensure_ascii=False) for mid in UNKNOWN)
    assert ('registration_unknown_members' in schema['required'])==(branch=='empty')
    assert agent().validate_final_answer(value,obs)==(True,'GROUNDED')
    validate(value,schema)

def test_new_success_supersedes_failure_and_replaces_old_unknowns():
    old=observations();old[0]['result']['evidence_id']='old'
    failure={'name':'member_cohort','result':{'status':'error','code':'SCOPE_DENIED','evidence_id':'failed','reason':'拒绝'}}
    current=observations(['Ulatest']);current[0]['result']['evidence_id']='latest'
    obs=old+[failure]+current;schema,value=draft(agent(),obs)
    assert value['registration_unknown_members']==['Ulatest']
    assert value['evidence_ids']==['latest']
    assert 'Ulatest' in value['summary'] and '拒绝' not in value['summary']
    assert not any(mid in value['summary'] for mid in UNKNOWN)
    validate(value,schema);assert agent().validate_final_answer(value,obs)==(True,'GROUNDED')

def test_prior_selection_details_and_knowledge_are_not_current_recommendation_basis():
    old=observations()
    old+=[{'name':'get_member','result':{'status':'ok','member_id':'Uold_detail','presentation_scope':'same_query_verified_cohort_context','evidence_id':'old-detail'}},
          {'name':'retrieve_knowledge','result':{'status':'ok','hits':[],'evidence_id':'old-knowledge'}}]
    last={'name':'member_cohort','result':{'status':'error','code':'MEMBER_TOOL_CONTRACT_FAILED','evidence_id':'latest'}}
    schema,value=draft(agent(),old+[last])
    assert 'Uold_detail' not in json.dumps([schema,value])
    assert value['evidence_ids']==['latest']
    assert PRESENT.suggestion_text('Uold_detail',old+[last]) is None
