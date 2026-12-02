#!/usr/bin/env python3
"""Build a traceable identity-review group without deciding or closing identities."""
from collections import Counter,defaultdict
from pathlib import Path
import argparse,csv,hashlib,json

def build(buckets,findings,orders):
    evidence=defaultdict(list)
    for finding in findings:
        for source in finding.get('source_ids',[]):
            if source in buckets:evidence[source].append(finding)
    counts=Counter(row['source_id'] for row in orders if row['source_id'] in buckets)
    rows=[]
    for source,bucket in sorted(buckets.items()):
        records=evidence[source]
        rows.append(dict(group_id='IDENTITY-G001',source_id=source,financial_bucket=bucket,
            accepted_order_count=counts[source],state='pending_evidence',
            evidence_state='finding_available' if records else 'missing_finding',
            references=' | '.join(sorted({f"{r['source_file']}:{r['source_row']}" for r in records})),
            record_ids=' | '.join(sorted({r['record_id'] for r in records})),
            reasons=' | '.join(sorted({r['reason'] for r in records})),
            basis_document_ids=' | '.join(sorted({r.get('raw',{}).get('basis_document_id','') for r in records})),
            handling='身份仍待核；财务桶保留；运营排除按账户级依据独立判断，不扩大至其他账户',
            needed='参考日有效、可定位账户与业务依据的核查或明确替代记录；接收不等于采用/关闭'))
    group=dict(issue_id='IDENTITY-G001',kind='身份待核分组',issue_count=int(bool(rows)),
        account_count=len(rows),accepted_order_count=sum(counts.values()),accounts_with_orders=sum(v>0 for v in counts.values()),
        state='pending_evidence',business_confirmed=False,adopted=False,closed=False,
        coordinator='老周协调技术；运营排除范围转小林；具体接收岗位和渠道待定',
        question='分组交接后按账户子项补证；账户登记异常不等于已核实自然人身份。未补证项保持原隔离/未决状态。',
        detail_file='identity-accounts.csv',denominator='来源账户；不是自然人数，也不是新增 12001 条独立访谈事项')
    return group,rows

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--prepared',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    p=Path(args.prepared)/'state';out=Path(args.output)
    if out.exists():raise ValueError('NEW_OUTPUT_REQUIRED')
    files=['unresolved_buckets.json','identity_findings.json','order_sources.csv','manifest.json']
    with (p/'order_sources.csv').open() as stream: orders=list(csv.DictReader(stream))
    group,rows=build(json.loads((p/files[0]).read_text()),json.loads((p/files[1]).read_text()),orders)
    manifest=json.loads((p/'manifest.json').read_text())
    group['input_sha256']={name:hashlib.sha256((p/name).read_bytes()).hexdigest() for name in files}
    group['reference_date']='2026-09-01';group['evidence_source']='本批 prepared/state 原始定位；无新增业务确认'
    out.mkdir(parents=True)
    (out/'identity-group.json').write_text(json.dumps(group,ensure_ascii=False,indent=2)+'\n')
    if rows:
        with (out/'identity-accounts.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    print(json.dumps(group,ensure_ascii=False))
if __name__=='__main__':main()
