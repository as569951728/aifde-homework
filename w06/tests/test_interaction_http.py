"""Real local HTTP protocol checks using a marked test application, not NL acceptance."""
from pathlib import Path
from types import SimpleNamespace
from threading import Thread
from urllib import request,error
import json
import pytest
from fde_product.w06.interaction_runtime import ACCOUNTS
from fde_product.w06.interaction_web import make_interactive_server
from fde_product.actions import ActionError

class App:
 def __init__(self,home):self.agent=SimpleNamespace(home=home);self.calls=[]
 def accounts_public(self):return [{'account_id':a,'role_name':a,'scope':a} for a in ACCOUNTS]
 def runtime_public(self):return {'mode':'recording','model':'test-only','candidate':'fixture'}
 def check_response(self,who,v):assert who==v['account']
 def run(self,text=None,session=None,identity=None,**kw):
  self.calls.append((text,session,identity,kw))
  if text=='模拟未知错误':raise ActionError('UNKNOWN_SAFE_CODE')
  return {'account':identity,'session_id':session,'status':'incomplete','observations':[{'result':{'status':'partial'}}],'result':{'summary':'本次资料，仍有待核项'}}

@pytest.fixture
def server(tmp_path):
 app=App(tmp_path);s=make_interactive_server(app,0);t=Thread(target=s.serve_forever,daemon=True);t.start()
 yield s,app
 s.shutdown();s.server_close();t.join()

def call(server,path,body=None,cookie=None,headers=None):
 s,_=server;url='http://127.0.0.1:'+str(s.server_port);h={'X-FDE-Client':'local-ui'}
 if cookie:h['Cookie']=cookie
 h.update(headers or {})
 req=request.Request(url+path,data=json.dumps(body).encode() if body is not None else None,headers=h)
 try:r=request.build_opener(request.ProxyHandler({})).open(req)
 except error.HTTPError as e:r=e
 raw=r.read();return r.status,json.loads(raw) if path!='/' else raw.decode(),r.headers.get('Set-Cookie')

def login(s,a,c=None):
 status,v,cookie=call(s,'/api/login',{'account_id':a},c);assert status==200;return cookie.split(';')[0],v

def test_login_refresh_continuous_input_and_switch_isolation(server):
 c,v=login(server,'store-1203-01');assert v['guidance']['members']==['U20f54d27ce5c668e409ab45d']
 assert call(server,'/api/session',cookie=c)[1]['account']['account_id']=='store-1203-01'
 q='我用自己的话问，不带测试标记';status,first,_=call(server,'/api/run',{'text':q},c);assert status==200
 session=first['session_id'];assert call(server,'/api/run',{'text':'然后呢？','session_id':session},c)[0]==200
 assert server[1].calls[:2]==[(q,session,'store-1203-01',{}),('然后呢？',session,'store-1203-01',{})]
 new,_=login(server,'store-9895-01',c)
 assert call(server,'/api/run',{'text':'旧cookie'},c)[1]['error']=='IDENTITY_REQUIRED'
 assert call(server,'/api/run',{'text':'借用旧任务','session_id':session},new)[1]['error']=='SESSION_IDENTITY_MISMATCH'
 assert call(server,'/api/run',{'text':'新问题'},new)[0]==200
 back,_=login(server,'store-1203-01',new)
 assert call(server,'/api/run',{'text':'继续旧任务','session_id':session},back)[0]==409

def test_errors_have_evidence_and_body_cannot_override_identity(server):
 s,v,_=call(server,'/api/run',{'text':'未登录'});assert s==409 and v['evidence']['error_code']=='IDENTITY_REQUIRED'
 c,_=login(server,'exec-01')
 assert call(server,'/api/run',{'text':'x','account_id':'hq-ops-01'},c)[1]['error']=='INVALID_REQUEST'
 s,v,_=call(server,'/api/run',{'text':'模拟未知错误'},c)
 assert s==409 and v['error']=='UNKNOWN_SAFE_CODE' and v['evidence']['request_id']==v['request_id']
 assert call(server,'/api/run',{'text':'正常新问题'},c)[0]==200
 assert call(server,'/api/logout',{},c)[0]==200
 assert not call(server,'/api/session',cookie=c)[1]['signed_in']

def test_foreign_origin_and_page_safety(server):
 assert call(server,'/api/login',{'account_id':'hq-ops-01'},headers={'Origin':'https://foreign.example'})[0]==409
 status,page,_=call(server,'/');assert status==200
 assert '这些文字只提供思路' in page and '不会触发预设脚本' in page
 assert 'textContent' in page and 'innerHTML' not in page and 'localStorage' not in page
