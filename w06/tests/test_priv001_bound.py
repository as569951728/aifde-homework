"""Original two HQ cases: actual Agent HTTP, checkpoints, audit/run and UI."""
import csv,json,os,sqlite3
from pathlib import Path
import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from test_r3_bound import installation,home
from test_live005_bound import execute

ROOT=Path(__file__).resolve().parents[1]
MID='U927c173d1ad5a45210a06c62'

@pytest.mark.parametrize('channel',['sms','telephone'])
def test_original_hq_tag_residual_removed_from_every_destination(home,channel):
    raw=next(r for r in csv.DictReader((ROOT/'inputs/w05-v6.1/evidence/inputs/raw/crm_member_export.csv').open(encoding='utf-8-sig')) if r['hy_id']=='QH10014250')
    outputs,bodies=execute(home,'PRIV001-'+channel,
        [[{'name':'get_member','args':{'member_id':MID,'channel':channel}}],'final'],
        a1=False,who='hq-ops-01',task_id='PRIV001-'+channel,
        question='核对获准的会员联系限制、来源及待核事项；不联系任何人。')
    out=outputs[-1];result=out['observations'][0]['result']
    assert out['result']['validation_passed'] and out['status']=='incomplete'
    assert result['policy']['channels']=={'sms':'blocked','telephone':'unknown'}
    evidence=next(x for x in result['policy']['restriction_evidence'] if x['source_file']=='crm_member_export.csv')
    assert evidence['source_id']=='CRM:QH10014250' and evidence['source_row']==14248
    assert evidence['quote']=='勿发短信-本人要求' and evidence['scope']=='sms'
    assert '勿发短信-本人要求' in out['result']['summary']
    assert 'CRM:QH10014250' in out['result']['summary'] and '14248' in out['result']['summary']
    if channel=='telephone':
        assert any(x['topic']=='contact_channel_scope' for x in result['follow_up_requirements'])
    else:
        assert result['follow_up_requirements']==[]
    for value in [raw['nm'],raw['mobile']]:assert value in out['result']['summary']
    serde=JsonPlusSerializer()
    with sqlite3.connect(home/'checkpoints.sqlite') as db:
        cp=[serde.loads_typed((k,b)) for k,b in db.execute('select type,checkpoint from checkpoints where thread_id=?',(out['session_id'],)).fetchall()]
    assert cp
    with sqlite3.connect(home/'w06-audit.sqlite') as db:
        audit=db.execute('select * from events where event_id=?',(out['audit_event'],)).fetchall()
        refs=db.execute('select evidence_json from event_evidence where event_id=?',(out['audit_event'],)).fetchall()
    run=json.loads((home/out['evidence_status']['run_record']['ref']).read_text())
    destinations={'model_http':bodies,'checkpoint':cp,'audit_and_run':[audit,refs,run],'authorized_ui':out}
    checks={}
    for dest,value in destinations.items():
        encoded=json.dumps(value,ensure_ascii=False,default=str)
        forbidden=['生鲜偏好','母婴-0到3岁']+([raw['nm'],raw['mobile']] if dest!='authorized_ui' else [])
        checks[dest]={s:encoded.count(s) for s in forbidden}
    folder=Path(os.environ['W06_DEV_EVIDENCE_DIR'])/'priv001';folder.mkdir(exist_ok=True)
    (folder/(channel+'.json')).write_text(json.dumps({'outputs':destinations,'residual_counts':checks,'real_calls':0},ensure_ascii=False,indent=2)+'\n')
    assert all(n==0 for v in checks.values() for n in v.values()),checks
