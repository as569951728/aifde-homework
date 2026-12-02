"""Evaluate S2 only on preserved S1 groups; never prepare/bind or compute candidates."""
from pathlib import Path
from collections import defaultdict,Counter
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib,importlib.util,json,sys,time
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05.records import public_materials
from fde_product.w05.constraints import Restriction,Exclusion
def save(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 out=Path(sys.argv[1]);assert not out.exists(),'NEW_S2_OUTPUT_REQUIRED';out.mkdir(parents=True)
 started=time.monotonic();raw=ROOT/'data/w05-v2';m=public_materials(raw)
 mapping_file=ROOT/'artifacts/w05/s1-identity-20261130-w05venv-run04/mapping.json'
 mapping=json.loads(mapping_file.read_text());mapped={r['source_id']:r for r in mapping};groups=defaultdict(list)
 for system,file,key in [('CRM','crm_member_export.csv','hy_id'),('POS','pos_member_export.csv','pos_member_id')]:
  for n,r in enumerate(m[file],1):
   sid=system+':'+r[key];mrow=mapped[sid];mid=mrow['member_id'] or 'X'+hashlib.sha256(sid.encode()).hexdigest()[:24]
   groups[mid].append({'source_id':sid,'system':system,'source_file':file,'source_row':n,'registered_store':r.get('reg_shop'),'raw':r})
 owner={a['source_id']:mid for mid,accounts in groups.items() for a in accounts}
 # Independent input-derived expected sets, saved before invoking S2.
 op=m['operational_verification.csv']
 assert all(r['status']=='current' and r['conclusion']=='confirmed' for r in op)
 employee_members={owner[r['source_id']] for r in op if r['kind']=='employee' and r['scope']=='member' and not owner[r['source_id']].startswith('X')}
 abnormal_sources={r['source_id'] for r in op if r['kind']=='abnormal_identity' and r['scope']=='account'}
 questions=json.loads((ROOT/'setup/20261201-data-review/workbook-data.json').read_text())['questions']
 expected={'group_count':len(groups),'source_count':len(owner),'verified_group_count':sum(not x.startswith('X') for x in groups),'unresolved_financial_objects':sum(x.startswith('X') for x in groups),
  'confirmed_employee_member_ids':sorted(employee_members),'confirmed_abnormal_source_ids':sorted(abnormal_sources),'pending_issue_ids':sorted(q['id'] for q in questions),
  'current_confirmation_ids':sorted(r['record_id'] for r in m['contact_scope_confirmation.csv'] if r['status']=='current'),
  'must_preserve':['all_152_existing_intent_issues_pending','no_actual_contact_authorization','all_restrictions_and_exclusions_validate_contract','no_financial_data_changes'],
  'not_claimed':['final_candidate_list','financial_eligibility','resolved_business_cases','prepare_bind','A_E']}
 save(out/'expected.json',expected)
 spec=importlib.util.spec_from_file_location('qinghe_s2_public',ROOT/'customer/w05/solution.py');impl=importlib.util.module_from_spec(spec);spec.loader.exec_module(impl)
 employee_actual=set();abnormal_actual=set();issue_actual=set();confirmation_actual=set();stats=Counter();pending=Counter();channels={c:Counter() for c in ['telephone','sms']};samples=[];new_notes=[]
 with (out/'policies.jsonl').open('w') as f:
  for mid,accounts in sorted(groups.items()):
   policy=impl.contact_constraints(mid,accounts,m,None)
   assert not policy['actual_contact_authorized']
   assert policy['verification_coverage_complete']
   for e in policy['restriction_evidence']:Restriction.model_validate(e)
   for e in policy['confirmed_exclusions']:Exclusion.model_validate(e)
   for e in policy['evidence_details']:
    if e['source_file']=='contact_scope_confirmation.csv' and e['state']=='adopted':confirmation_actual.add(e['raw']['record_id'])
   if policy['member_excluded']:employee_actual.add(mid)
   abnormal_actual.update(policy['account_exclusions'])
   stats['groups']+=1;stats['has_pending']+=bool(policy['pending_verifications']);stats['member_excluded']+=policy['member_excluded'];stats['all_accounts_excluded']+=policy['all_source_accounts_excluded']
   for c in channels:channels[c][policy['channels'][c]]+=1
   for p in policy['pending_verifications']:
    pending[p['reason']]+=1
    if p.get('issue_id'):issue_actual.add(p['issue_id'])
    if p['reason']=='UNREVIEWED_FREE_TEXT':new_notes.append({'member_id_reference':mid,**p})
   if any(p.get('issue_id') in ['WILL-001','WILL-027','WILL-028','WILL-033','WILL-035'] for p in policy['pending_verifications']):samples.append(policy)
   f.write(json.dumps(policy,ensure_ascii=False,allow_nan=False)+'\n')
 assert employee_actual==employee_members
 assert abnormal_actual==abnormal_sources
 assert issue_actual==set(expected['pending_issue_ids'])
 assert confirmation_actual==set(expected['current_confirmation_ids'])
 assert len(owner)==163666 and len(groups)==87822
 assert all(sha(raw/n)==s for n,s in m['manifest']['sha256'].items())
 save(out/'representative-policies.json',samples)
 save(out/'unreviewed-crm-notes.json',{'meaning':'未经过本轮语义核查的CRM自由文本，程序保守标待审；不是已确认拒绝或新增业务排除结论，不自动覆盖415项台账。','records':new_notes})
 save(out/'summary.json',{'at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),'elapsed_seconds':round(time.monotonic()-started,3),'scope':'S2函数全批次计算；使用已保存S1身份分组，不是完整prepare或最终名单',
  'source_count':len(owner),'group_count':len(groups),'verified_group_count':expected['verified_group_count'],'unresolved_financial_objects':expected['unresolved_financial_objects'],
  'stats':dict(stats),'channel_states':{c:dict(v) for c,v in channels.items()},'pending_reason_record_counts':dict(pending),'existing_pending_issue_count':len(issue_actual),'new_unreviewed_note_rows':len(new_notes),
  'employee_expected_equals_actual':True,'abnormal_expected_equals_actual':True,'existing_152_questions_preserved':True,'contracts_validated':True,'source_hashes_unchanged':True,
  'valid_scope_confirmations_preserved':len(confirmation_actual),
  'mapping_sha256':sha(mapping_file),'implementation_sha256':{str(p.relative_to(ROOT)):sha(p) for p in [ROOT/'customer/w05/solution.py',ROOT/'customer/w05/contact_rules.py',ROOT/'customer/w05/contact_intent_review.json']},
  'policies_sha256':sha(out/'policies.jsonl'),'actual_contact_authorized':False,'financial_recomputed':False,'prepare_bind':False,'formal_acceptance':False})
 print(json.dumps(json.loads((out/'summary.json').read_text()),ensure_ascii=False))
if __name__=='__main__':main()
