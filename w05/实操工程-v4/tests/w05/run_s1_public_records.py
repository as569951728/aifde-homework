"""Run only S1 against public records; not prepare, finance, contact or A–E.

Outputs are an intermediate analysis batch. Input CSVs and prior W04 results stay frozen.
"""
import csv
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import sys
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'platform'))
from fde_product.w05.records import public_materials
from fde_product.w05.identity import resolve


def dump(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    output=Path(sys.argv[1]).resolve()
    if output.exists():raise ValueError('NEW_S1_OUTPUT_REQUIRED')
    output.mkdir(parents=True)
    started=time.monotonic();created=datetime.now(timezone.utc).isoformat()
    # Saved before computing: expected source/account invariants and explicitly scoped cases.
    expected={'all_sources':'Every exported source occurs exactly once in mapping and in one financial owner group.',
              'A01':'RV-522e6a064093616aac62 is retained as missing-source history, not an edge or invented source.',
              'A02':'MG-3b3252281c913f405f78 is a same edge; its failed attempt is not an edge. Whole-component status is not assumed.',
              'attributes':'Raw values/source rows remain traceable; registration stores equal known source registration union.',
              'immutable':'Raw CSVs, W04 accepted records, metrics and public framework are unchanged.',
              'not_claimed':['precise natural-person total','operational candidate list','finance recalculation','generated ORM/database','W05 full environment','official A–E']}
    dump(output/'expected.json',expected)
    raw=ROOT/'data/w05-v2';material=public_materials(raw)
    source_before={name:digest(raw/name) for name in material['manifest']['sha256']}
    accounts=[]
    for system,filename,idfield,store in [('CRM','crm_member_export.csv','hy_id','reg_shop'),('POS','pos_member_export.csv','pos_member_id',None)]:
        for row,record in enumerate(material[filename],1):
            registered=unicodedata.normalize('NFKC',record[store]).strip().upper() if store else None
            accounts.append({'source_id':system+':'+record[idfield],'system':system,'source_file':filename,
                             'source_row':row,'registered_store':registered,'raw':record})
    path=ROOT/'customer/w05/solution.py';spec=importlib.util.spec_from_file_location('qinghe_s1_run',path)
    customer=importlib.util.module_from_spec(spec);spec.loader.exec_module(customer)
    decision=customer.identity_evidence(accounts,material)
    dump(output/'identity-evidence.json',decision)
    mapping=resolve([a['source_id'] for a in accounts],decision['evidence'],mapping_version=decision['rule_version'],verified_singletons=decision['verified_singletons'])
    dump(output/'mapping.json',mapping)
    assert len(mapping)==len(accounts) and len({m['source_id'] for m in mapping})==len(accounts)
    by_source={a['source_id']:a for a in accounts};mapped={m['source_id']:m for m in mapping}
    assert set(mapped)==set(by_source)
    groups=defaultdict(list)
    for account in accounts:
        sid=account['source_id'];mid=mapped[sid]['member_id'] or 'X'+hashlib.sha256(sid.encode()).hexdigest()[:24]
        groups[mid].append(account)
    audit=[];attrs_counts=Counter();samples={};all_owners=set()
    exemplar={'CRM:QH10047866','POS:POS58564','CRM:QH10073317'}
    with (output/'member-attributes.jsonl').open('w') as stream:
        for mid,records in sorted(groups.items()):
            attrs=customer.member_attributes(mid,records)
            expected_stores=sorted({r['registered_store'] for r in records if r['registered_store']})
            assert attrs['registered_stores']==expected_stores
            assert set(attrs['source_ids'])=={r['source_id'] for r in records}
            assert not (all_owners & set(attrs['source_ids']));all_owners.update(attrs['source_ids'])
            assert {r['source_id']:r['raw'] for r in attrs['sources']}=={r['source_id']:r['raw'] for r in records}
            status='unresolved' if mid.startswith('X') else 'verified'
            row={'member_id':mid,**attrs,'identity_status':status}
            stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            attrs_counts[status]+=1
            attrs_counts['name_conflict_objects']+=int('name' in attrs['conflicts'])
            attrs_counts['tier_conflict_objects']+=int('tier' in attrs['conflicts'])
            attrs_counts['no_known_registration_objects']+=int(not attrs['registered_stores'])
            if exemplar & set(attrs['source_ids']):samples[mid]=row
            if len(samples)<9 and (status=='unresolved' or attrs['conflicts']):samples.setdefault(mid,row)
    assert all_owners==set(by_source)
    # A missing historical relation is not a current graph edge.
    assert 'CRM:QH10031411' not in by_source
    assert not any(e['evidence_id']=='RV-522e6a064093616aac62' for e in decision['evidence'])
    assert any(f.get('record_id')=='RV-522e6a064093616aac62' and f['reason']=='SOURCE_NOT_IN_EXPORT' for f in decision['findings'])
    migration=[e for e in decision['evidence'] if e['evidence_id']=='MG-3b3252281c913f405f78']
    assert len(migration)==1 and migration[0]['relation']=='same'
    assert not any(e['evidence_id']=='MG-3b3252281c913f405f78-attempt' for e in decision['evidence'])
    # Keep graph-level unresolved/conflict records separate from customer input findings.
    pending=[m for m in mapping if m['status'] in ['unresolved','conflict']]
    dump(output/'identity-pending-sources.json',pending)
    dump(output/'sample-members.json',samples)
    a01=[f for f in decision['findings'] if f.get('record_id')=='RV-522e6a064093616aac62']
    a02=[e for e in decision['evidence'] if e['evidence_id']=='MG-3b3252281c913f405f78']
    dump(output/'real-case-checks.json',{'A01':{'expected':expected['A01'],'result':'passed','findings':a01,'existing_source_mapping':mapped['CRM:QH10073317']},
          'A02':{'expected':expected['A02'],'result':'passed','accepted_evidence':a02,'source_mappings':[mapped[s] for s in ['CRM:QH10047866','POS:POS58564']]}})
    assert source_before=={name:digest(raw/name) for name in source_before}
    source_counts=Counter(a['system'] for a in accounts)
    summary={'id':'W05-S1-public-records-01','created_at':created,'elapsed_seconds':round(time.monotonic()-started,3),
             'scope':'S1 identity/attributes intermediate batch; not full prepare',
             'data_version':material['manifest'].get('id',material['manifest'].get('version')),
             'rule_version':decision['rule_version'],'reference_date':material['reference_date'],
             'source_account_count':len(accounts),'source_accounts_by_system':dict(source_counts),
             'evidence_count':len(decision['evidence']),'evidence_by_relation':dict(Counter(e['relation'] for e in decision['evidence'])),
             'mapping_sources_by_status':dict(Counter(m['status'] for m in mapping)),
             'financial_object_count':len(groups),'attribute_object_counts':dict(attrs_counts),
             'findings_by_reason':dict(Counter(f['reason'] for f in decision['findings'])),
             'checks':{'source_account_conservation':True,'exactly_one_financial_owner':True,'raw_attributes_preserved':True,
                       'known_registration_union':True,'A01_A02':True,'source_files_unchanged':True},
             'limits':expected['not_claimed'],'natural_person_total':'pending','official_A_E':'not_run',
             'runtime':{'python':sys.executable,'pydantic':importlib.metadata.version('pydantic'),'PyYAML':importlib.metadata.version('PyYAML'),
                        'note':'Interpreter and installed package versions recorded for this run; full lock verification is a separate environment receipt.',
                        'prefix':sys.prefix},
             'source_sha256':source_before,'code_sha256':digest(path),'model_source_sha256':digest(ROOT/'customer/w05/member.linkml.yaml'),
             'public_resolver_sha256':digest(ROOT/'platform/fde_product/w05/identity.py')}
    summary['artifacts']={p.name:{'bytes':p.stat().st_size,'sha256':digest(p)} for p in output.iterdir() if p.is_file()}
    dump(output/'summary.json',summary)
    print(json.dumps({k:summary[k] for k in ['scope','elapsed_seconds','source_account_count','source_accounts_by_system','evidence_by_relation','mapping_sources_by_status','financial_object_count','attribute_object_counts','findings_by_reason','checks']},ensure_ascii=False))


if __name__=='__main__':main()
