"""Audit root-relative document/index references; retain historical provenance."""
from pathlib import Path
import argparse, hashlib, json, re
ROOT=Path(__file__).resolve().parents[1]
PREFIX=r'(?:delivery|setup|evidence|artifacts|docs|acceptance|acceptance-console|work|requests|reports|tests|customer|platform|tools|data)'
FILE=re.compile(r'(?<![\w/.-])'+PREFIX+r'/[\w./-]+?\.(?:jsonl|json|csv|yaml|yml|md|html|log|txt|py|sql)(?![A-Za-z0-9_.-])')
DIRECTORY=re.compile(r'(?<![\w/.-])'+PREFIX+r'/[A-Za-z0-9_./-]+(?=[\s`"\u3000-\u303f]|$)')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()

def audit(root=ROOT):
    files={root/'README.md',root/'AGENTS.md',root/'artifacts/w05/mvp_v1_report.json'}
    files.update((root/'docs').rglob('*.md'))
    files.update((root/'reports').glob('*.html'))
    files.update((root/'acceptance').glob('*.md'))
    for directory in ['evidence','setup']:
        for p in (root/directory).rglob('*.json'):
            if any(w in p.name for w in ['validation','evaluation','expected','status','handoff','plan-before']):files.add(p)
    # Follow document hyperlinks recursively, including inherited W04 basis.
    hyperlinks=[];visited=set();queue=list(files)
    while queue:
        p=queue.pop()
        if p in visited or not p.is_file():continue
        visited.add(p);text=p.read_text()
        for link in re.findall(r'\]\(([^)]+)\)',text)+re.findall(r'''(?:href|src)=["']([^"']+)''',text):
            if link.startswith(('http:','https:','#','data:','mailto:')):continue
            name=link.split('#')[0]
            target=(p.parent/name).resolve()
            inside=target.is_relative_to(root.resolve())
            row={'document':str(p.relative_to(root)),'reference':link,'kind':'document_link',
                 'status':'resolved' if inside and target.exists() else 'unresolved'}
            if inside:row['resolved_path']=str(target.relative_to(root.resolve()))
            hyperlinks.append(row)
            if inside and target.is_file() and target.suffix in ['.md','.html']:
                local=root/target.relative_to(root.resolve())
                files.add(local);queue.append(local)
    # Raw model responses, source data and before-fix copies stay immutable.
    # Audit current report/index navigation; original runtime absolute paths
    # are separately enumerated, never presented as portable execution paths.
    records=list(hyperlinks); absolute=[]
    for p in sorted(files):
        if not p.is_file():continue
        rel=str(p.relative_to(root));text=p.read_text()
        historical=rel.startswith(('evidence/history/','evidence/packaging-','setup/')) or 'before-' in p.name
        refs=set(FILE.findall(text))
        for q in DIRECTORY.findall(text):
            if not any(q.startswith(n) or n.startswith(q) for n in refs):refs.add(q.rstrip('/'))
        if p.suffix=='.json':
            def walk(v,loc='$'):
                if isinstance(v,dict):
                    for k,x in v.items():walk(x,loc+'/'+k)
                elif isinstance(v,list):
                    for i,x in enumerate(v):walk(x,loc+'/'+str(i))
                elif isinstance(v,str) and v.startswith(('/Users/','/tmp/','/private/')):
                    absolute.append({'document':rel,'field':loc,'original':v,'classification':'historical_execution_location','instruction':'not a portable command or current dependency'})
            walk(json.loads(text))
        for name in sorted(refs):
            pth=root/name
            row={'document':rel,'reference':name}
            if pth.exists():
                row['status']='resolved';row['kind']='file' if pth.is_file() else 'directory'
                if pth.is_file() and name!='delivery/reference-audit.json':row['sha256']=sha(pth)
            elif name.startswith('data/w05-v2'):
                raw=json.loads((root/'requests/raw-input-provenance.json').read_text())['raw_files_sha256']
                n=name.removeprefix('data/w05-v2/');row['status']='external_original_input' if n in raw or name=='data/w05-v2' else 'unresolved'
            elif name.startswith('work/') and not name.startswith(('work/library','work/inputs')):
                row['status']='historical_runtime_location' if historical else 'generated_output_or_command_example'
                row['instruction']='New directory must generate its own state; use docs/w05/delivery-reproduction.md. Not copied as an active runtime.'
            else:row['status']='unresolved'
            records.append(row)
    # Strict schema-aware navigation also handles bare filenames and lists.
    report=json.loads((root/'artifacts/w05/mvp_v1_report.json').read_text())
    strict=list(report['baseline_evidence'])+list(report['current_evidence'])
    for c in report['verification_cases']:
        strict+=c['evidence_files']+list(c['inputs'].values())
        v=c['expected_from_public_evidence'];strict+=v if isinstance(v,list) else [v]
    strict += [c['evidence'] for c in report['change_log'] if 'evidence' in c]
    for p in files:
        if p.name=='case-validation.json':
            strict += [v['evidence'] for v in json.loads(p.read_text()).get('agent_cases',{}).values()]
    bad=sorted(set(n for n in strict if not (root/n).exists()))
    missing=[r for r in records if r['status']=='unresolved']
    return {'passed':not bad and not missing,'scanned_files':[str(p.relative_to(root)) for p in sorted(files) if p.is_file()],
            'records':records,'absolute_historical_provenance':absolute,'strict_navigation_count':len(strict),'strict_unresolved':bad,'unresolved':missing,
            'notice':'Recursive string references in selected reports, validation/expectation indexes and change documents. Raw model responses, original tabular records and before-fix copies are immutable history, not rewritten. Generated work paths are declared separately; no historical run is relabelled as current.'}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args()
    value=audit();out=Path(a.output)
    if out.exists():raise ValueError('NEW_AUDIT_OUTPUT_REQUIRED')
    out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'passed':value['passed'],'documents':len(value['scanned_files']),'references':len(value['records']),'unresolved':value['unresolved'],'strict_unresolved':value['strict_unresolved']},ensure_ascii=False,indent=2))
    raise SystemExit(not value['passed'])
