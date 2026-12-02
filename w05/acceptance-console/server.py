"""Local Ant Design Pro acceptance console; business tools are always read-only."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import argparse, json, sys, os, threading, mimetypes, importlib.util
from data import ROOT, APP, catalog, issues, totals, historical, resolution,sha
from store import Store
from lab import Lab
WORK=APP/'work';WORK.mkdir(exist_ok=True)
MODEL_LOCK=threading.Lock()

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def run_agent(store,id):
    agent=None
    try:
        with MODEL_LOCK:
            r=store.get(id);r['state']='running';store.update(r)
            sys.path.insert(0,str(ROOT/'platform'))
            launcher=module('console_deepseek_launcher',ROOT/'tools/w05_deepseek.py')
            env=launcher.configured_environment(os.environ)
            from fde_product.w05.binding import bind
            from fde_product.business import import_sample
            home=WORK/'agent-home-v4'
            if not (home/'member-binding.json').exists():bind(ROOT/'work/prepared-v4',home,ROOT/'customer/w05/solution.py')
            if not (home/'sample.sqlite').exists():import_sample(ROOT/'sample_data',home/'sample.sqlite')
            adapter=module('console_current_adapter',ROOT/'customer/w05/agent_adapter_current.py')
            from fde_product.models import CompatibleModel
            model=CompatibleModel(url=env['FDE_MODEL_URL'],key=env['FDE_MODEL_KEY'],model=env['FDE_MODEL_NAME'],request_profile=env['FDE_MODEL_PROFILE'],max_tokens=8192,retry_max_tokens=16384,timeout=90,retry_timeout=180)
            agent=adapter.CurrentMemberAgent(home,model,member_binding=home/'member-binding.json',role='analyst')
            response=agent.run(r['prompt'],r.get('session_id'),False)
            response['customer_agent_adapter_sha256']=sha(ROOT/'customer/w05/agent_adapter_current.py')
            store.finish(id,response)
    except Exception as e:
        code=getattr(e,'code',None)
        safe=code if isinstance(code,str) and len(code)<100 and all(ch.isupper() or ch.isdigit() or ch=='_' for ch in code) else type(e).__name__
        store.fail(id,'运行未完成：'+safe+'。检查 DeepSeek 配置与网络后重新运行；本次不能作为通过依据。')
    finally:
        if agent:agent.close()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,status,obj,content='application/json; charset=utf-8'):
        body=json.dumps(obj,ensure_ascii=False).encode() if content.startswith('application/json') else obj
        self.send_response(status);self.send_header('Content-Type',content);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write(body)
    def allowed(self):
        host=self.headers.get('Host','');return host in [f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}']
    def do_GET(self):
        if not self.allowed():return self.send(403,{'error':'仅支持本机访问'})
        u=urlparse(self.path);q=parse_qs(u.query);store=self.server.store
        try:
            if u.path=='/api/bootstrap':return self.send(200,{'cases':catalog(),'totals':totals(),'model_configured':bool(os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('FDE_MODEL_KEY')),'model':os.getenv('FDE_MODEL_NAME','deepseek-flash'),'reviews':store.records('reviews')})
            if u.path=='/api/runs':return self.send(200,store.list_runs())
            if u.path.startswith('/api/runs/'):return self.send(200,store.get(u.path.split('/')[-1]))
            if u.path.startswith('/api/historical/'):
                cid=u.path.split('/')[-1]
                if cid not in {x['id'] for x in catalog()}:raise ValueError('案例不存在')
                return self.send(200,historical(cid))
            if u.path=='/api/identity-accounts.csv':return self.send(200,(ROOT/'acceptance/identity-handoff/identity-accounts.csv').read_bytes(),'text/csv; charset=utf-8')
            if u.path=='/api/issues':
                rows=issues();kind=q.get('kind',[''])[0];keyword=q.get('keyword',[''])[0].lower()
                rows=[x for x in rows if (not kind or x['kind']==kind) and (not keyword or keyword in json.dumps(x,ensure_ascii=False).lower())]
                page=max(1,int(q.get('current',['1'])[0]));size=min(100,max(1,int(q.get('pageSize',['10'])[0])))
                return self.send(200,{'data':[{k:v for k,v in x.items() if k!='original'} for x in rows[(page-1)*size:page*size]],'total':len(rows),'success':True})
            if u.path.startswith('/api/issues/'):
                row=next((x for x in issues() if x['id']==u.path.split('/')[-1]),None)
                if not row:raise ValueError('问题不存在')
                return self.send(200,{**row,'resolution':resolution(row)})
            if u.path in ['/api/reviews','/api/drafts']:return self.send(200,store.records(u.path.split('/')[-1]))
            if u.path=='/api/lab':return self.send(200,self.server.lab.status())
            if u.path=='/api/export':return self.send(200,{'scope':'个人试用记录和材料登记草稿；不代表正式业务验收','reviews':store.records('reviews'),'drafts':store.records('drafts'),'runs':store.list_runs(),'synthetic_lab':self.server.lab.status(),'business_signoff':False})
            if u.path.startswith('/api/'):return self.send(404,{'error':'接口不存在'})
            dist=(APP/'dist').resolve();path=(dist/unquote(u.path).lstrip('/')).resolve()
            if not path.is_relative_to(dist):return self.send(403,{'error':'禁止访问'})
            if not path.is_file():path=dist/'index.html'
            return self.send(200,path.read_bytes(),mimetypes.guess_type(path)[0] or 'application/octet-stream')
        except (ValueError,TypeError) as e:return self.send(400,{'error':str(e)})
        except Exception:return self.send(500,{'error':'读取失败，请检查本地服务与资料文件'})
    def do_POST(self):
        if not self.allowed() or self.headers.get('X-FDE-Client')!='acceptance-console' or self.headers.get('Origin') not in [None,'http://'+self.headers.get('Host','')]:return self.send(403,{'error':'请求来源无效'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=50000:raise ValueError('请求体大小无效')
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict):raise ValueError('请求格式无效')
            store=self.server.store
            if self.path=='/api/shutdown':
                with self.server.jobs_lock:
                    if any(r['state'] in ['queued','running'] for r in store.list_runs()) or self.server.lab.status().get('busy'):
                        return self.send(409,{'error':'仍有任务运行，请完成后再重启；没有中断任务。'})
                    self.server.stopping=True
                self.send(202,{'state':'stopping','records_preserved':True})
                threading.Thread(target=self.server.shutdown,daemon=True).start()
                return
            if self.path=='/api/runs':
                with self.server.jobs_lock:
                    if self.server.stopping:return self.send(503,{'error':'服务正在重启，请稍后刷新'})
                    r=store.create_run(body.get('case_id'),body.get('text'),body.get('token'),body.get('parent'))
                    if r['state']=='queued' and r['id'] not in self.server.submitted:
                        self.server.submitted.add(r['id']);self.server.pool.submit(run_agent,store,r['id'])
                return self.send(202,r)
            if self.path=='/api/reviews':return self.send(201,store.review(body.get('run_id'),body.get('decision'),body.get('reviewer'),body.get('note',''),body.get('checked')))
            if self.path=='/api/drafts':return self.send(201,store.draft(body))
            if self.path=='/api/lab/next':
                with self.server.jobs_lock:
                    if self.server.stopping:return self.send(503,{'error':'服务正在重启，请稍后刷新'})
                    return self.send(202,self.server.lab.start(body.get('reset') is True))
            return self.send(404,{'error':'接口不存在'})
        except (ValueError,TypeError) as e:return self.send(400,{'error':str(e)})
        except Exception:return self.send(500,{'error':'处理失败；没有形成有效验收结论'})

def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8782);args=p.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.store=Store(WORK/'console.sqlite');server.store.recover();server.lab=Lab(WORK);server.lab.recover();server.pool=ThreadPoolExecutor(max_workers=1);server.submitted=set();server.jobs_lock=threading.Lock();server.stopping=False
    print(f'W05 acceptance console: http://127.0.0.1:{args.port}/',flush=True)
    try:server.serve_forever()
    finally:server.server_close();server.pool.shutdown(wait=False)
if __name__=='__main__':main()
