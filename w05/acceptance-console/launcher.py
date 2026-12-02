"""Start the local console independently of a temporary execution terminal.

Credentials are inherited in memory, never copied into files or logs. Starting
this server makes no model request; only a user-triggered case does that.
"""
from pathlib import Path
import argparse, fcntl, getpass, http.client, json, os, subprocess, sys, time
APP = Path(__file__).resolve().parent
WORK = APP / 'work'
PORT = 8782

def prepare_credentials(restarting=False):
    if os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('FDE_MODEL_KEY'):
        return
    if sys.stdin.isatty():
        key=getpass.getpass('请输入 DeepSeek API Key（不回显、不保存到文件）：').strip()
        if key:os.environ['DEEPSEEK_API_KEY']=key;return
    if restarting:
        raise RuntimeError('新启动终端缺少 DeepSeek 凭据，已取消重启并保留旧服务。请在本机终端重新运行并输入密钥。')

def probe():
    connection = http.client.HTTPConnection('127.0.0.1', PORT, timeout=2)
    try:
        connection.request('GET', '/api/bootstrap')
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError('端口已有其他服务，请先核对占用进程。')
        data = json.loads(response.read())
        if {c.get('id') for c in data.get('cases', [])} != {'A1','A2','B-1203','B-1004','C-phone','C-unknown','E-buyer','NL-SCOPE-CARD','NL-SCOPE-OR','NL-SCOPE-FOUR'}:
            raise RuntimeError('端口已有其他服务，请先核对占用进程。')
        return True
    except (ConnectionError, OSError):
        return False
    finally:
        connection.close()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--restart',action='store_true',help='空闲时正常退出旧服务，再继承当前环境启动')
    args=parser.parse_args()
    WORK.mkdir(exist_ok=True)
    with (WORK/'launcher.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if probe():
            if not args.restart:
                print(f'验收演示台已在运行：http://127.0.0.1:{PORT}/')
                print('若模型持续连接失败，请运行 ./start.command --restart 更新服务连接环境。')
                return
            prepare_credentials(restarting=True)
            connection=http.client.HTTPConnection('127.0.0.1',PORT,timeout=5)
            try:
                connection.request('POST','/api/shutdown','{}',{'Content-Type':'application/json','X-FDE-Client':'acceptance-console'})
                response=connection.getresponse();body=json.loads(response.read())
                if response.status!=202:raise RuntimeError(body.get('error','服务不支持正常重启，请先核对版本。'))
            finally:connection.close()
            deadline=time.monotonic()+10
            while probe():
                if time.monotonic()>deadline:raise RuntimeError('旧服务尚未退出，请稍后重试；没有强行停止任务。')
                time.sleep(.25)
        else:
            prepare_credentials()
        if os.environ.get('CODEX_NETWORK_PROXY_ACTIVE')=='1':
            print('注意：当前继承 Codex 临时网络，仅用于本次调试；稳定演示请在本机终端运行 ./start-local.command。')
        with (WORK/'server.log').open('ab', buffering=0) as log:
            process = subprocess.Popen(
                [sys.executable, '-u', str(APP/'server.py'), '--port', str(PORT)],
                cwd=APP, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True, close_fds=True,
            )
        (WORK/f'server-{PORT}.pid').write_text(str(process.pid)+'\n')
        deadline = time.monotonic()+15
        while time.monotonic()<deadline:
            if process.poll() is not None:
                raise RuntimeError('服务未能启动，请查看 work/server.log。')
            if probe():
                print(f'后台启动成功：http://127.0.0.1:{PORT}/')
                print('可以关闭启动终端；电脑重启后请再次运行 start.command。')
                print('运行日志：'+str(WORK/'server.log'))
                return
            time.sleep(.25)
        raise RuntimeError('启动检查超时，请查看 work/server.log，勿反复启动。')

if __name__=='__main__':
    try:main()
    except Exception as error:
        print(str(error),file=sys.stderr)
        sys.exit(1)
