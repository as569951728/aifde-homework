#!/usr/bin/env python3
"""Local real natural interaction entry. No scripts, seven-question permit or default budget increase."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]


def bootstrap_sources():
    """Verify source closure before importing any project code (operator entry is externally hashed)."""
    manifest=json.loads((ROOT/'source-manifest.json').read_text())
    files=manifest['files']
    encoded_files=json.dumps(files,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if manifest['candidate_sha256']!=hashlib.sha256(encoded_files).hexdigest():raise ValueError('W06_CANDIDATE_MANIFEST')
    skipped={'work','.venv','__pycache__','.pytest_cache','.git'}
    meta={'source-manifest.json','assembly-receipt.json'}
    actual={str(p.relative_to(ROOT)) for p in ROOT.rglob('*') if p.is_file()
            and not skipped.intersection(p.relative_to(ROOT).parts) and str(p.relative_to(ROOT)) not in meta}
    if actual!=set(files):raise ValueError('W06_CANDIDATE_SOURCE_CLOSURE')
    for name,expected in files.items():
        path=ROOT/name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError('W06_CANDIDATE_DRIFT')
    for directory in ('platform','customer','tools'):
        if any((ROOT/directory).rglob('*.pyc')):raise ValueError('W06_BYTECODE_CACHE_NOT_ALLOWED')
    return manifest['candidate_sha256']


sys.dont_write_bytecode=True
sys.path[:0]=[str(ROOT/'platform'),str(ROOT/'tools')]
os.environ['DBT_SEND_ANONYMOUS_USAGE_STATS']='false'
os.environ['PYSTOW_HOME']=str(ROOT/'work/pystow')

def main():
    bootstrap_sources()
    from fde_product.w06.egress import DirectTransport,ControlledModel,private_write,encoded,error_code
    from fde_product.w06.interaction_runtime import open_budget_group,open_installation_budget_group,create_interactive_permit,InteractiveApplication,private_dir
    from fde_product.w06.interaction_preflight import preflight
    from fde_product.web import make_server
    from w06_delivery import validate_home,open_agent,in_work
    import uuid,getpass
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home',required=True,type=Path);parser.add_argument('--offline-receipt',required=True,type=Path)
    parser.add_argument('--budget-group',type=Path);parser.add_argument('--prior-plan',type=Path)
    parser.add_argument('--independent-installation',action='store_true',
                        help='A separate course operator only; fixed persistent work/installation-budget, never reset an existing author pool.')
    parser.add_argument('--port',type=int,default=8768);parser.add_argument('--ready-file',type=Path)
    args=parser.parse_args()
    if args.independent_installation:
        if args.budget_group is not None or args.prior_plan is not None:
            parser.error('independent installation cannot import or replace an existing author pool')
    elif args.budget_group is None or args.prior_plan is None:
        parser.error('existing operator requires both --budget-group and --prior-plan')
    home=in_work(args.home);validate_home(home)
    folder=private_dir(private_dir(home/'interactive-starts')/uuid.uuid4().hex)
    app=model=agent=None;key=None
    try:
        present=[k for k in ('FDE_MODEL_KEY','DEEPSEEK_API_KEY') if os.environ.get(k)]
        if len(present)>1:raise ValueError('CREDENTIAL_SOURCE_CONFLICT')
        key=os.environ[present[0]] if present else getpass.getpass('DeepSeek 密钥（隐藏输入，仅当前进程使用）：') if sys.stdin.isatty() else None
        admission=preflight(home,args.offline_receipt,folder,key)
        if args.independent_installation:
            group=open_installation_budget_group(ROOT/'work/installation-budget')
        else:
            prior=json.loads(args.prior_plan.read_text())['prior']
            group=open_budget_group(args.budget_group,'live',prior)
        private_write(home/'interaction-run.claim',encoded({'purpose':'natural_interaction','admission':str(folder/'admission.json')}))
        permit=create_interactive_permit(home,'live',group,admission=admission)
        model=ControlledModel(permit,DirectTransport(key));key=None
        agent=open_agent(home,model);app=InteractiveApplication(agent,model)
        with make_server(app,port=args.port,actions=False) as server:
            ready={'url':'http://127.0.0.1:'+str(server.server_port),'candidate_sha256':json.loads((ROOT/'source-manifest.json').read_text())['candidate_sha256'],'mode':'live','permit':str(permit),'home':str(home),'natural_interaction_independent_accepted':False}
            private_write(folder/'server-ready.json',encoded(ready))
            if args.ready_file:private_write(args.ready_file,encoded(ready))
            print(json.dumps(ready,ensure_ascii=False),flush=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
    except Exception as exc:
        code=error_code(exc);private_write(folder/'start-failure.json',encoded({'code':code,'stage':'startup','inference_calls':0 if model is None else None,'key_saved':False}))
        print(json.dumps({'ready':False,'code':code,'evidence':str(folder/'start-failure.json')},ensure_ascii=False),flush=True);return 1
    finally:
        key=None
        if app:app.close()
        else:
            if agent:agent.close()
            if model:model.close()
    return 0

if __name__=='__main__':raise SystemExit(main())
