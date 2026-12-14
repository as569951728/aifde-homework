#!/usr/bin/env python3
"""Start a separate course operator's installation; never use to reset an author's pool.

Use the installed environment's Python. Each start uses a new home while keeping
work/installation-budget and all earlier homes. No prior private author files needed.
"""
import argparse
from datetime import datetime,timezone
import json,os
from pathlib import Path
import subprocess,sys,uuid

ROOT=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'tools'))
from w06_interact import bootstrap_sources


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepared',type=Path,default=Path('work/prepared-delivery-01'))
    parser.add_argument('--offline-receipt',type=Path,required=True)
    parser.add_argument('--port',type=int,default=8770)
    args=parser.parse_args()
    candidate=bootstrap_sources()
    prepared=(ROOT/args.prepared).resolve()
    proof=args.offline_receipt.resolve(strict=True)
    if not prepared.is_relative_to(ROOT/'work') or not prepared.is_dir():
        raise SystemExit('PREPARED_DIRECTORY_WITHIN_WORK_REQUIRED')
    data=json.loads(proof.read_text())
    if data.get('schema')!='w06-interaction-offline-1' or data.get('candidate_sha256')!=candidate or data.get('decision')!='passed':
        raise SystemExit('W06_INTERACTION_OFFLINE_REQUIRED')
    stamp=uuid.uuid4().hex;run=ROOT/'work/installation-starts'/stamp
    run.mkdir(parents=True,mode=0o700)
    home=ROOT/'work'/('home-install-'+stamp)
    clean={k:os.environ[k] for k in ('PATH','HOME','TMPDIR','LANG') if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',DBT_SEND_ANONYMOUS_USAGE_STATS='false',PYSTOW_HOME=str(ROOT/'work/pystow'))
    stages=[['tools/w06_bind_local.py','--home',str(home),'--prepared',str(prepared)],
            ['tools/product.py','init','--home',str(home)],['tools/w06_delivery.py','check','--home',str(home)]]
    for i,argv in enumerate(stages):
        with (run/(str(i)+'.log')).open('x') as f:
            result=subprocess.run([sys.executable,'-I','-B',*argv],cwd=ROOT,env=clean,stdout=f,stderr=subprocess.STDOUT)
        if result.returncode:
            print(json.dumps({'ready':False,'stage':i,'inference_calls':0,'evidence':str(run)},ensure_ascii=False));return 1
    for name in ('FDE_MODEL_KEY','DEEPSEEK_API_KEY'):
        if name in os.environ:clean[name]=os.environ[name]
    argv=[sys.executable,'-I','-B',str(ROOT/'tools/w06_interact.py'),'--home',str(home),
          '--offline-receipt',str(proof),'--independent-installation','--port',str(args.port),'--ready-file',str(run/'ready.json')]
    (run/'launch.json').write_text(json.dumps({'candidate_sha256':candidate,'purpose':'separate_course_installation',
        'created_at':datetime.now(timezone.utc).isoformat(),'home':str(home),'credentials_saved':False,
        'budget_root':str(ROOT/'work/installation-budget'),'old_author_batch_executed':False},ensure_ascii=False,indent=2)+'\n')
    os.chdir(ROOT);os.execve(sys.executable,argv,clean)


if __name__=='__main__':raise SystemExit(main())
