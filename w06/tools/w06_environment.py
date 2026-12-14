#!/usr/bin/env python3
"""Dependency and startup checks only. Does not run business or acceptance tests."""
import argparse
from datetime import datetime
import inspect
import json
import os
from pathlib import Path
import sys
import threading
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'platform'))
os.environ.pop('FDE_W06_REGRESSION_DEFAULT_IDENTITY', None)
os.environ.setdefault('PYSTOW_HOME', str(ROOT / 'work/pystow'))
os.environ.setdefault('DBT_SEND_ANONYMOUS_USAGE_STATS', 'false')


class NoExternalModel:
    mode = 'disabled'

    def __init__(self):
        self.calls = 0

    def complete(self, messages, tools):
        from fde_product.models import ModelError
        self.calls += 1
        raise ModelError('ENVIRONMENT_PREVIEW_MODEL_DISABLED')


def initialize(home):
    from w06_delivery import validate_home
    validate_home(home)
    from fde_product.w05.registry import product_extension
    model = NoExternalModel()
    cls, extension = product_extension(home)
    from fde_product.w06.agent import SecureMemberAgent
    if cls is not SecureMemberAgent:
        raise ValueError('FORMAL_AGENT_REQUIRED')
    return cls(home, model, **extension), model


def class_source(cls):
    # Course customer loaders do not insert modules into sys.modules.
    # Function code locations still identify their actual source files.
    try:
        return inspect.getfile(cls)
    except TypeError:
        methods = [v for v in cls.__dict__.values() if inspect.isfunction(v)]
        return inspect.getfile(methods[0]) if methods else None


def startup(home):
    from fde_product.web import make_server
    from fde_product.w05.versioning import verify_inputs
    result = {'scope': 'dependency loading and local HTTP page only', 'business_queries_run': 0,
              'formal_acceptance_run': False, 'required_policy': 'qinghe-course-exp@3', 'passed': False}
    agent = model = server = thread = None
    try:
        member = json.loads((home/'member-binding.json').read_text())
        inputs = verify_inputs((home/member['project']).resolve().parent)
        result['verified_preparation_inputs'] = len(inputs['files'])
        agent, model = initialize(home)
        service = agent.member_service
        result['loaded'] = {
            'agent_class': type(agent).__name__, 'agent_file': inspect.getfile(type(agent)),
            'service_class': type(service.implementation).__name__,
            'service_mro_files': [{'class': c.__name__, 'file': class_source(c)}
                                  for c in type(service.implementation).__mro__ if c is not object],
            'project': str(service.project), 'state': str(service.implementation.state),
            'identity_aware': service.identity_aware, 'policy': service.policy.stamp(),
            'presentation_version': getattr(service.presentation, 'VERSION', 'course-default'),
        }
        server = make_server(agent, port=0, actions=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:' + str(server.server_port)
        opener = build_opener(ProxyHandler({}))
        with opener.open(base + '/', timeout=10) as response:
            body = response.read()
            result['page'] = {'http_status': response.status, 'login_ui_loaded': b'/api/login' in body}
        with opener.open(base + '/api/accounts', timeout=10) as response:
            accounts = json.loads(response.read())['accounts']
            result['account_directory'] = {'http_status': response.status, 'account_count': len(accounts)}
        result['passed'] = (result['page']['http_status'] == 200 and result['page']['login_ui_loaded']
                            and result['account_directory']['http_status'] == 200
                            and result['loaded']['identity_aware'] and model.calls == 0)
    except Exception as exc:
        result['error'] = {'type': type(exc).__name__, 'message': str(exc)}
    finally:
        if server:
            if thread:
                server.shutdown()
            server.server_close()
        if thread:
            thread.join(timeout=5)
        if agent:
            agent.close()
        result['model_calls'] = model.calls if model else 0
        result['server_stopped'] = thread is None or not thread.is_alive()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['environment', 'startup', 'check', 'serve'])
    parser.add_argument('--home', required=True)
    parser.add_argument('--out')
    parser.add_argument('--port', type=int, choices=[8767], default=8767)
    args = parser.parse_args()
    from w06_delivery import local_environment, verify_sources
    local_environment()
    if (ROOT/'assembly-receipt.json').exists():
        verify_sources()
    home = (ROOT / args.home).resolve()
    if args.command == 'serve':
        from fde_product.web import make_server
        agent, model = initialize(home)
        server = None
        try:
            server = make_server(agent, port=args.port, actions=False)
            print('W06 V6.1 本地环境预览：http://127.0.0.1:' + str(server.server_port), flush=True)
            print('可查看登录页面。此入口关闭模型调用，按已绑定岗位只读预览；脚本化业务演示使用 w06_delivery.py demo。Ctrl+C 停止。', flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if server:
                server.server_close()
            agent.close()
        return
    stamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f')
    out = Path(args.out).resolve() if args.out else ROOT / 'work/environment-checks' / stamp
    out.mkdir(parents=True, exist_ok=False)
    result = {'out': str(out), 'formal_acceptance_run': False, 'checks': {}}
    if args.command in ['environment', 'check']:
        from w06_delivery import installed
        result['checks']['environment'] = {**installed(), 'passed': True}
    if args.command in ['startup', 'check']:
        result['checks']['startup'] = startup(home)
    result['passed'] = all(v['passed'] for v in result['checks'].values())
    (out / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'passed': result['passed'], 'receipt': str(out / 'receipt.json')}, ensure_ascii=False))
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
