#!/usr/bin/env python3
"""Local controlled-model entry. prepare/run defaults to recording and never borrows a live key."""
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
if __name__=='__main__':
    try:bootstrap_sources()
    except Exception:
        print('{"status":"stopped","code":"W06_CANDIDATE_BOOTSTRAP_FAILED"}');raise SystemExit(1)
sys.path.insert(0,str(ROOT/'platform'))
os.environ.pop('FDE_W06_REGRESSION_DEFAULT_IDENTITY',None)
os.environ['DBT_SEND_ANONYMOUS_USAGE_STATS']='false'
os.environ['PYSTOW_HOME']=str(ROOT/'work/pystow')

from fde_product.w06.egress import (ControlledModel,RecordingTransport,DirectTransport,create_permit,
    plain_json,private_write,encoded,require,sha,error_code,validate_attestations,check_environment,require_unused_sessions)
from fde_product.w06.budget import BudgetLedger


def verify_sources():
    return bootstrap_sources()


def home_path(value):
    home=(ROOT/value).resolve(strict=True)
    require(home.parent==ROOT/'work','W06_CONTROLLED_HOME_REQUIRED')
    return home


def load_permit(path):
    path=Path(path).resolve(strict=True);p=plain_json(path)
    home=home_path(p['home'])
    require(path==home/'controlled'/p['batch_id']/'permit.json','W06_BATCH_PATH')
    return path,p


def run(permit_path):
    check_environment()
    candidate=verify_sources();permit_path,p=load_permit(permit_path);home=Path(p['home']);folder=permit_path.parent
    tasks=plain_json(folder/'tasks.json')
    if p['mode']=='live':require_unused_sessions(home,tasks)
    # A stopped/interrupted batch is never restarted. A new explicit batch is required.
    private_write(folder/'run.started.json',encoded({'at':datetime.now(timezone.utc).isoformat(),'candidate_sha256':candidate}))
    model=agent=None;results=[];started=[];ok=False;failure=None
    try:
        if p['mode']=='live':
            validate_attestations(p['attestations'],home)
            # Only this explicitly selected branch reads a credential. No key is written or printed.
            selected=p['attestations']['credential_env']
            require([name for name in ('DEEPSEEK_API_KEY','FDE_MODEL_KEY') if name in os.environ]==[selected],
                    'W06_CREDENTIAL_SOURCE_CONFLICT')
            key=os.environ.get(selected)
            transport=DirectTransport(key)
            key=None
        else:
            require(p['mode']=='recording','W06_BATCH_MODE')
            current={'reply':None}
            transport=RecordingTransport(lambda body:current['reply'](body))
        model=ControlledModel(permit_path,transport)
        from w06_delivery import open_agent,validate_home
        validate_home(home)
        agent=open_agent(home,model)
        a1_succeeded=False
        for task in tasks:
            if task['id']=='W05-MODEL-A2':require(a1_succeeded,'W06_A1_SUCCESS_REQUIRED')
            model.select_task(task['id'])
            started.append(task['id'])
            if p['mode']=='recording':
                if 'responses' in task:
                    replies=iter(task['responses'])
                    current['reply']=lambda body:next(replies)
                else:
                    from fde_product.w06.recording import RecordingModel
                    fixture=RecordingModel(folder/'fixture-unused',plan=task.get('plan'),metric_plan=task.get('metric_plan'))
                    def reply(body):
                        fixture.count+=1
                        msg=fixture.reply(fixture.kind(body['messages'],body.get('tools',[])),body['messages'],body.get('tools',[]))
                        # Synthetic usage is explicitly labelled by batch mode; never treated as real billing.
                        return {'choices':[{'message':msg,'finish_reason':'tool_calls' if msg.get('tool_calls') else 'stop'}],
                                'usage':{'prompt_tokens':0,'completion_tokens':0,'total_tokens':0}}
                    current['reply']=reply
            result=agent.run(task['text'],task['session_id'],identity=task['account_id'],action_mode=False)
            identity=agent.member_service.identity(task['account_id'])
            if p['mode']=='live':
                private_write(folder/(task['id']+'.raw-result.json'), encoded(result))
            projected=agent.member_service.policy_for(identity).before_log(identity,'run_record',result,task['session_id'])
            require(projected.get('code')!='W06_LOG_PROJECTION_FAILED','W06_LOG_PROJECTION_FAILED')
            private_write(folder/(task['id']+'.result.json'),encoded(projected))
            results.append({'id':task['id'],'status':result.get('status'),'evidence_file':task['id']+'.result.json'})
            require(model.failure_code is None and not model.ledger.snapshot()['stopped'],model.failure_code or 'W06_BATCH_STOPPED')
            if task['id']=='W05-MODEL-A1':
                a1_succeeded=result.get('status')=='completed' and result.get('result',{}).get('validation_passed') is True
        require(model.failure_code is None and not model.ledger.snapshot()['stopped'],'W06_BATCH_STOPPED')
        ok=True
    except BaseException as exc:
        failure=(model.failure_code if model else None) or error_code(exc)
        if model:model.abort(failure)
    finally:
        if agent:agent.close()
        if model:
            if ok:model.ledger.stop('BATCH_COMPLETED')
            status=model.ledger.snapshot();model.close()
        else:
            ledger=BudgetLedger(folder/'budget.sqlite',p['batch_id'])
            if failure:ledger.stop(failure)
            status=ledger.snapshot();ledger.close()
        receipt={'candidate_sha256':candidate,'batch_id':p['batch_id'],'mode':p['mode'],
                 'execution_completed':ok,'business_acceptance':False,'failure_code':failure,
                 'diagnostic_failure_code':getattr(model,'diagnostic_failure_code',None),
                 'external_model_calls':None if p['mode']=='live' else 0,
                 'external_send_attempts':getattr(model.transport,'send_attempts',0) if model else 0,
                 'parsed_success_responses':getattr(model.transport,'parsed_success_responses',0) if model else 0,
                 'request_attempts':status['physical_requests'],'tasks':results,'budget':status,
                 'started_tasks':started,
                 'started_without_result':[t for t in started if t not in {r['id'] for r in results}],
                 'not_executed_tasks':[t['id'] for t in tasks if t['id'] not in started],
                 'note':'recording模式用量是夹具值；不能证明自主规划或实际外发效果'}
        private_write(folder/'run-receipt.json',encoded(receipt))
    return receipt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    prepare=sub.add_parser('prepare');prepare.add_argument('--home',required=True);prepare.add_argument('--tasks',required=True)
    prepare.add_argument('--mode',choices=['recording','live'],default='recording');prepare.add_argument('--attestations')
    execute=sub.add_parser('run');execute.add_argument('--permit',required=True)
    for command in ('status','stop'):
        p=sub.add_parser(command);p.add_argument('--permit',required=True)
    sub.add_parser('verify')
    args=parser.parse_args()
    try:
        if args.command=='verify':out={'candidate_sha256':verify_sources(),'verified':True}
        elif args.command=='prepare':
            check_environment()
            candidate=verify_sources();home=home_path(args.home)
            from w06_delivery import validate_home
            validate_home(home)
            if args.mode=='recording':require(args.attestations is None,'W06_RECORDING_HAS_NO_LIVE_ATTESTATIONS')
            attestations=plain_json(args.attestations) if args.attestations else None
            p=create_permit(home,args.mode,plain_json(args.tasks),attestations=attestations)
            out={'permit':str(p),'mode':args.mode,'candidate_sha256':candidate,'external_model_calls':0}
        elif args.command=='run':out=run(args.permit)
        else:
            path,p=load_permit(args.permit)
            ledger=BudgetLedger(path.parent/'budget.sqlite',p['batch_id'])
            try:
                if args.command=='stop':ledger.stop('OPERATOR_STOP')
                out=ledger.snapshot()
            finally:ledger.close()
        # Only coarse execution state goes to stdout; full local evidence remains in the private batch directory.
        print(json.dumps({k:v for k,v in out.items() if k not in ('tasks','attempts')},ensure_ascii=False,indent=2))
        if args.command=='run' and not out['execution_completed']:raise SystemExit(1)
    except Exception as exc:
        print(json.dumps({'status':'stopped','code':error_code(exc)},ensure_ascii=False));raise SystemExit(1)


if __name__=='__main__':main()
