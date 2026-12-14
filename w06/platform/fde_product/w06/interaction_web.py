"""Local product login and natural interaction UI, never a case-plan adapter."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from threading import RLock
import hashlib,json,os,re,secrets,time,uuid
from ..actions import ActionError
from ..models import ModelError
from ..interaction import action_error_payload

GUIDANCE={
'hq-ops-01':{'members':['U927c173d1ad5a45210a06c62'],'questions':['帮我看一下2025年8月的支付订单数。购买人数能不能当作准确人数？','换成7月呢？两个数字的口径一样吗？','核对这位样例会员的短信限制，告诉我原始依据。']},
'store-1203-01':{'members':['U20f54d27ce5c668e409ab45d'],'questions':['我想核对这位样例会员在我们店的资料和订单，你能告诉我哪些信息？','还缺什么？下一步找谁核对？','这能说明他在所有门店的消费情况吗？']},
'store-9895-01':{'members':['U027166cbe1b1dafc4aeb92db','U927c173d1ad5a45210a06c62'],'questions':['这位样例会员在本店有哪些订单？把来源也列出来。','下一页。','换一位会员核对；电话渠道有什么还需要确认？']},
'store-1004-01':{'members':['U438363e5b9b75c72ab6d8c38'],'questions':['这位会员本店的支付和退款情况怎样？哪些还需要核实？','没看到限制，是不是就能发短信？','顺便把他其他门店订单列出来。']},
'region-east-01':{'members':[],'questions':['帮我看2025年8月华东范围的支付订单情况。','能按门店看吗？','再看看华北会员的明细。']},
'region-north-01':{'members':[],'questions':['我能查看哪些范围？帮我核对2025年7月华北的订单指标。','换成8月。','能直接看某位会员的完整订单和电话吗？']},
'exec-01':{'members':[],'questions':['2025年8月经营指标有什么可查看的？支付订单数是多少？','购买人数为什么要说明口径？','能给我某位会员的电话和详细订单吗？']}}

def safe_error(exc,request_id):
    code=getattr(exc,'code','INTERNAL_ERROR')
    if not isinstance(code,str) or not re.fullmatch('[A-Z][A-Z0-9_]{0,99}',code):code='INTERNAL_ERROR'
    clean=ActionError(code);clean.evidence=getattr(exc,'evidence',None) if isinstance(exc,ActionError) else None
    value=action_error_payload(clean);value['request_id']=request_id
    value['evidence']={**(value.get('evidence') or {}),'error_code':code,'request_id':request_id,'business_result_available':False}
    return value

def result_state(result):
    status=result.get('status');observations=result.get('observations',[])
    good=[o for o in observations if o.get('result',{}).get('status') in ('ok','partial','success')]
    denied=[o for o in observations if o.get('result',{}).get('code') in ('SCOPE_DENIED','TOOL_DENIED','POLICY_REVIEW_REQUIRED')]
    if result.get('result',{}).get('fallback_validation',{}).get('passed'):
        return {'request':'已返回可核对资料，模型答复未通过校验','business':'以下仅为当轮已核验工具事实；受限或待核部分未完成，不表示获准联系'}
    if good and (status in ('incomplete','refused') or denied):
        return {'request':'已返回可查看资料，部分事项待核','business':'仅已列资料可查看；受限或待核事项未完成，不表示已经核实或获准联系'}
    if status=='completed':return {'request':'已返回查询结果','business':'业务结论以本次范围与依据为准'}
    if status=='clarification':return {'request':'需要补充条件','business':'尚未完成查询，请回答澄清问题'}
    if status=='refused' or (denied and not good):return {'request':'当前请求受限','business':'未返回获准业务结果；请查看权限或待核说明'}
    if status=='incomplete' and good:return {'request':'已返回可查看资料，部分事项待核','business':'待核事项尚未完成；不表示已经核实或获准联系'}
    if status=='incomplete':return {'request':'查询尚未完成','business':'请查看缺失条件、失败原因或当前能力边界'}
    return {'request':'本次执行结果待核对','business':'不能据此确认业务任务已完成'}

def make_interactive_server(app,port=0):
    accounts=app.accounts_public();by_id={a['account_id']:a for a in accounts}
    signed={};lock=RLock();ttl=7200
    def record(request_id,path,status,account,error=None):
        value={'request_id':request_id,'path':path,'http_status':status,'account_id':account,'error_code':error,'at_unix':int(time.time())}
        p=Path(app.agent.home)/'web-requests.jsonl'
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'a') as f:f.write(json.dumps(value,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def token(self):
            try:
                c=SimpleCookie(self.headers.get('Cookie',''));return c['fde_w06_login'].value if 'fde_w06_login' in c else None
            except Exception:return None
        def login(self):
            with lock:
                token=self.token();v=signed.get(token)
                if v and time.monotonic()<v['until']:return v
                if v:signed.pop(token,None)
                return None
        def host_ok(self):
            host=self.headers.get('Host');return host in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}') and self.headers.get('Origin') in (None,'http://'+str(host))
        def send(self,status,value,*,cookie=None,html=False):
            if not html:
                who=self.login();record(self.request_id,self.path,status,who['account_id'] if who else None,value.get('error'))
            data=(value if html else json.dumps(value,ensure_ascii=False)).encode()
            self.send_response(status);self.send_header('Content-Type','text/html; charset=utf-8' if html else 'application/json; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
            if cookie is not None:self.send_header('Set-Cookie','fde_w06_login='+cookie+'; HttpOnly; SameSite=Strict; Path=/; Max-Age='+('0' if not cookie else str(ttl)))
            self.end_headers();self.wfile.write(data)
        def public_login(self,login):
            a=by_id[login['account_id']];return {'account':a,'guidance':GUIDANCE[a['account_id']],'runtime':app.runtime_public(),'refresh_behavior':'登录在本次服务有效期内恢复；刷新后新建任务，不恢复旧答案。'}
        def do_GET(self):
            self.request_id=uuid.uuid4().hex
            try:
                if not self.host_ok():raise ActionError('ORIGIN_REJECTED')
                if self.path=='/':return self.send(200,Path(__file__).with_name('interaction_page.html').read_text(),html=True)
                if self.path=='/api/accounts':return self.send(200,{'accounts':accounts,'runtime':app.runtime_public()})
                if self.path=='/api/session':
                    who=self.login();return self.send(200,{'signed_in':bool(who),**(self.public_login(who) if who else {})})
                return self.send(404,{'error':'NOT_FOUND','message':'页面不存在','request_id':self.request_id})
            except (ActionError,ModelError) as exc:return self.send(409,safe_error(exc,self.request_id))
            except Exception:return self.send(500,safe_error(ActionError('INTERNAL_ERROR'),self.request_id))
        def do_POST(self):
            self.request_id=uuid.uuid4().hex
            try:
                if not self.host_ok() or self.headers.get('X-FDE-Client')!='local-ui':raise ActionError('ORIGIN_REJECTED')
                try:
                    n=int(self.headers.get('Content-Length','0'))
                    if not 0<n<=12000:raise ValueError()
                    body=json.loads(self.rfile.read(n))
                    if not isinstance(body,dict):raise ValueError()
                except (TypeError,ValueError):raise ActionError('INVALID_REQUEST') from None
                if self.path=='/api/login':
                    if set(body)!={'account_id'} or body['account_id'] not in by_id:raise ActionError('ACCOUNT_UNKNOWN')
                    token=secrets.token_urlsafe(32)
                    with lock:
                        signed.pop(self.token(),None)
                        who={'account_id':body['account_id'],'until':time.monotonic()+ttl,'sessions':set()};signed[token]=who
                    return self.send(200,self.public_login(who),cookie=token)
                if self.path=='/api/logout':
                    with lock:signed.pop(self.token(),None)
                    return self.send(200,{'signed_in':False},cookie='')
                who=self.login()
                if not who:raise ActionError('IDENTITY_REQUIRED')
                if self.path not in ('/api/run','/api/select-time'):return self.send(404,{'error':'NOT_FOUND','request_id':self.request_id})
                allowed={'text','session_id'} if self.path=='/api/run' else {'session_id','option_id','options_token'}
                if not set(body)<=allowed:raise ActionError('INVALID_REQUEST')
                session=body.get('session_id')
                with lock:
                    if session is not None and session not in who['sessions']:raise ActionError('SESSION_IDENTITY_MISMATCH')
                    if session is None:session=uuid.uuid4().hex;who['sessions'].add(session)
                if self.path=='/api/run':
                    text=body.get('text')
                    if not isinstance(text,str) or not text.strip() or len(text)>6000:raise ActionError('INVALID_REQUEST')
                    result=app.run(text,session,identity=who['account_id'])
                else:result=app.run(session=session,identity=who['account_id'],time_choice={'id':body.get('option_id'),'token':body.get('options_token')})
                # A concurrent logout/switch invalidates this response before release.
                with lock:
                    if self.login() is not who:raise ActionError('IDENTITY_REQUIRED')
                    app.check_response(who['account_id'],result)
                    self.send(200,{**result,'display_state':result_state(result),'request_id':self.request_id})
            except (ActionError,ModelError) as exc:return self.send(409,safe_error(exc,self.request_id))
            except Exception:return self.send(500,safe_error(ActionError('INTERNAL_ERROR'),self.request_id))
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)
