"""Read-only checks of the isolated reconstruction; no formal artifacts changed."""
from pathlib import Path
import hashlib, json, sys
import argparse
parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
ROOT=Path(__file__).resolve().parents[1]
HERE=Path(args.output).resolve()
if HERE.exists():raise ValueError('NEW_VERIFICATION_OUTPUT_REQUIRED')
HERE.mkdir(parents=True)
sys.path.insert(0, str(ROOT / 'platform'))
from fde_product.w05.runtime import MemberService
from fde_product.w05.versioning import verify_inputs
from fde_product.metrics.engine import query_worker
read = lambda p: json.loads(p.read_text())
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
P = ROOT / 'work/prepared-v4'
H = ROOT / 'work/home-v4'
checks = {}
checks['project_validation'] = read(P/'project/validation.json')['passed']
inputs = verify_inputs(P)
checks['prepared_inputs_local'] = all((P/n).resolve().is_relative_to(ROOT) for n in inputs['files'])
binding = read(H/'member-binding.json')
checks['binding_dependencies_local'] = all((H/n).resolve().is_relative_to(ROOT) for n in binding['module_dependencies'])
checks['binding_hashes_current'] = all(sha((H/n).resolve()) == h for n,h in binding['module_dependencies'].items())
for p in (ROOT/'artifacts/w05/state').iterdir():
    if p.is_file() and p.name != 'manifest.json':
        checks['state:'+p.name] = sha(p) == sha(P/'state'/p.name)
checks['reconciliation'] = read(ROOT/'artifacts/w05/reconciliation.json') == read(P/'reconciliation.json')
svc = MemberService(H/'member-binding.json')
fields = {
    'member_cohort': ['member_ids','unknown_members','blocked_members','registration_unknown_members','condition_hit_member_ids','review_totals','query','actual_contact_authorized'],
    'get_member': ['attributes','policy','last_effective_purchase','actual_contact_authorized','recommendation_allowed'],
    'member_relations': ['accounts','registered_stores','orders','cards','coverage','page'],
}
out = HERE/'direct-rebuild'; out.mkdir(exist_ok=False)
for request in sorted((ROOT/'evidence/course-ae/requests').glob('*.json')):
    q = read(request)
    actual = svc.call(q['name'], q['args'])
    expected = read(ROOT/'evidence/course-ae/direct'/request.name)
    (out/request.name).write_text(json.dumps(actual,ensure_ascii=False,indent=2))
    checks[request.stem+':status'] = actual['status'] == expected['status']
    for f in fields[q['name']]:
        checks[request.stem+':'+f] = actual.get(f) == expected.get(f)
    if q['name'] == 'member_cohort':
        checks[request.stem+':pagination'] = {k:v for k,v in actual['page'].items() if k!='snapshot_token'} == {k:v for k,v in expected['page'].items() if k!='snapshot_token'}
    print(request.stem, actual['status'], flush=True)
expected = read(ROOT/'evidence/course-ae/expected-before-run.json')
for metric in ['net_sales_cents','buyer_count']:
    actual = query_worker(P/'project',{'metrics':[metric],'start':'2025-09-01','end':'2026-09-01','group_by':[],'filters':[]})
    (out/('metric-'+metric+'.json')).write_text(json.dumps(actual,ensure_ascii=False,indent=2))
    checks['metric:'+metric] = actual.get('status')=='ok' and actual.get('rows')==[[expected[metric]]]
result = {'passed':all(checks.values()),'checks':checks,'failed':[k for k,v in checks.items() if not v], 'prepared_inputs':len(inputs['files']),'binding_dependencies':len(binding['module_dependencies']), 'scope':'V4.1 ZIP在新目录prepare/bind/init后，状态及A～C/E直接查询与已留证结果对照；两项指标对照既有独立预期。不是本轮新模型调用或重新独立推导全部业务预期。', 'dependencies_reused':True,'raw_input_hashes_verified':True}
(HERE/'rebuild-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps({'passed':result['passed'],'checks':len(checks),'failed':result['failed']},ensure_ascii=False),flush=True)
from w05_reference_audit import audit
refs=audit(ROOT)
(HERE/'references.json').write_text(json.dumps(refs,ensure_ascii=False,indent=2))
print(json.dumps({'reference_passed':refs['passed'],'documents':len(refs['scanned_files']),'references':len(refs['records']),'unresolved':refs['unresolved']},ensure_ascii=False))
sys.exit(not (result['passed'] and refs['passed']))
