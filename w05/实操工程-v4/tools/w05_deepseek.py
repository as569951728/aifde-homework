"""Explicit DeepSeek launch policy; credentials remain in the process environment."""
from pathlib import Path
import argparse,json,os,subprocess,sys
ROOT=Path(__file__).resolve().parents[1]
def configured_environment(env):
 result=dict(env);url=env.get('FDE_MODEL_URL') or 'https://api.deepseek.com/chat/completions'
 if url not in ('https://api.deepseek.com/chat/completions','https://api.deepseek.com/v1/chat/completions'):raise ValueError('DEEPSEEK_OFFICIAL_ENDPOINT_REQUIRED')
 key=env.get('DEEPSEEK_API_KEY') or env.get('FDE_MODEL_KEY')
 if not key:raise ValueError('DEEPSEEK_KEY_REQUIRED')
 model=env.get('FDE_MODEL_NAME') or 'deepseek-flash'
 if model not in ('deepseek-flash','deepseek-v4-pro'):raise ValueError('DEEPSEEK_MODEL_REQUIRED')
 result.update(FDE_MODEL_URL=url,FDE_MODEL_KEY=key,FDE_MODEL_NAME=model,FDE_MODEL_PROFILE='deepseek-low',FDE_MODEL_MAX_TOKENS='8192',FDE_MODEL_RETRY_MAX_TOKENS='16384',FDE_MODEL_TIMEOUT='90',FDE_MODEL_RETRY_TIMEOUT='180')
 return result
def public_config(env):return {k:env[k] for k in ['FDE_MODEL_URL','FDE_MODEL_NAME','FDE_MODEL_PROFILE','FDE_MODEL_MAX_TOKENS','FDE_MODEL_RETRY_MAX_TOKENS']}
def probe(env):
 sys.path.insert(0,str(ROOT/'platform'))
 from fde_product.models import CompatibleModel,ModelError,call_summary
 # Small synthetic tool loop only, never customer facts or credentials in output.
 model=CompatibleModel(url=env['FDE_MODEL_URL'],key=env['FDE_MODEL_KEY'],model=env['FDE_MODEL_NAME'],request_profile=env['FDE_MODEL_PROFILE'],max_tokens=2048,retry_max_tokens=4096,timeout=45,retry_timeout=60)
 messages=[{'role':'system','content':'This is a synthetic API integration probe. Call echo_probe once with token w05-synthetic, then reply with JSON {"status":"ok"}. Do not use any other tools.'},{'role':'user','content':'Run the synthetic probe now.'}]
 tools=[{'type':'function','function':{'name':'echo_probe','description':'Returns the supplied synthetic test token.','parameters':{'type':'object','properties':{'token':{'type':'string','enum':['w05-synthetic']}},'required':['token'],'additionalProperties':False}}}]
 calls=[]
 try:
  message,_=model.complete(messages,tools);calls.append(call_summary(model));tc=message.get('tool_calls',[])
  if len(tc)!=1 or tc[0]['function']['name']!='echo_probe' or json.loads(tc[0]['function']['arguments'])!={'token':'w05-synthetic'}:raise ValueError('PROBE_TOOL_CONTRACT_MISMATCH')
  messages += [message,{'role':'tool','tool_call_id':tc[0]['id'],'content':'{"token":"w05-synthetic","status":"ok"}'}]
  final,_=model.complete(messages,[]);calls.append(call_summary(model))
  if json.loads(final.get('content') or '{}')!={'status':'ok'}:raise ValueError('PROBE_FINAL_CONTRACT_MISMATCH')
  return {'success':True,'live_model_call':True,'synthetic_only':True,'tool_round_trip':True,'configuration':public_config(env),'calls':calls,'real_A_E_executed':False}
 except (ModelError,ValueError) as e:
  return {'success':False,'live_model_call':True,'synthetic_only':True,'configuration':public_config(env),'error':getattr(e,'code',str(e)),'calls':calls+[call_summary(model)],'real_A_E_executed':False}
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['doctor','probe','run','serve']);p.add_argument('--output');p.add_argument('--home');p.add_argument('--text');p.add_argument('--session');p.add_argument('--port',type=int);a=p.parse_args()
 env=configured_environment(os.environ)
 if a.command in ['run','serve']:
  if not a.home:p.error('--home is required')
  home=Path(a.home).resolve()
  if not (home/'member-binding.json').is_file():raise ValueError('W05_MEMBER_BINDING_REQUIRED')
  import importlib.util
  spec=importlib.util.spec_from_file_location('deepseek_member_agent',ROOT/'customer/w05/agent_adapter_current.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  from fde_product.models import CompatibleModel
  model=CompatibleModel(url=env['FDE_MODEL_URL'],key=env['FDE_MODEL_KEY'],model=env['FDE_MODEL_NAME'],request_profile=env['FDE_MODEL_PROFILE'],max_tokens=8192,retry_max_tokens=16384)
  agent=module.CurrentMemberAgent(home,model,member_binding=home/'member-binding.json',role='analyst')
  try:
   if a.command=='serve':
    from fde_product.web import serve
    serve(agent,a.port or 8765,False)
   else:
    result=agent.run(a.text,a.session,False);result['customer_agent_adapter_sha256']=__import__('hashlib').sha256(Path(module.__file__).read_bytes()).hexdigest();print(json.dumps(result,ensure_ascii=False,indent=2))
  finally:agent.close()
  return 0
 if a.output and Path(a.output).exists():raise ValueError('NEW_OUTPUT_REQUIRED')
 result={'success':True,'credential_present':True,'configuration':public_config(env),'network_call_performed':False} if a.command=='doctor' else probe(env)
 if a.output:Path(a.output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
 print(json.dumps({k:v for k,v in result.items() if k!='calls'},ensure_ascii=False));return 0 if result['success'] else 1
if __name__=='__main__':
 try:sys.exit(main())
 except ValueError as e:raise SystemExit(str(e)) from None
