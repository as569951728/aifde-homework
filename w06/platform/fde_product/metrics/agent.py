"""Natural language -> validated intent -> native SQL -> executed evidence."""
import json,uuid,time,threading,os
from pathlib import Path
from .common import read,dump,call_json
ROOT=Path(__file__).resolve().parents[3]
# Row cap for what the model reads (answer stage and the outer Agent's tool message).
# query_result.json and the returned result keep every row; only the model's view is capped.
ANSWER_MAX_ROWS_DEFAULT=500
def answer_max_rows():
 try:value=int(os.environ.get('FDE_ANSWER_MAX_ROWS',''))
 except ValueError:return ANSWER_MAX_ROWS_DEFAULT
 return value if value>0 else ANSWER_MAX_ROWS_DEFAULT
def _cell_key(value):
 if isinstance(value,(int,float)) and not isinstance(value,bool):return (0,value,'')
 return (1,0,'' if value is None else str(value))
def limit_rows(result,limit=None):
 """Unchanged when rows fit; otherwise the first N rows sorted by the group columns, with the total."""
 rows=result.get('rows') if isinstance(result,dict) else None
 limit=limit or answer_max_rows()
 if not isinstance(rows,list) or len(rows)<=limit:return result
 columns=result.get('columns') if isinstance(result.get('columns'),list) else []
 metrics=set((result.get('intent') or {}).get('metrics') or []) if isinstance(result.get('intent'),dict) else set()
 group=[i for i,c in enumerate(columns) if c not in metrics] or list(range(len(columns)))
 ordered=sorted(rows,key=lambda row:tuple(_cell_key(row[i]) if isinstance(row,list) and i<len(row) else (2,0,'') for i in group))
 location='；完整结果在本次运行目录的 query_result.json' if result.get('diagnostic_detail')!='metadata_only' else ''
 note=f'本次结果共 {len(rows):,} 行，这里只给了按分组列升序排列后的前 {limit:,} 行{location}。回答必须说明共多少行、这里只看了前多少行，不能把这些行当成全部，也不能据此给出全体排名或合计。'
 return {**result,'rows':ordered[:limit],'rows_total':len(rows),'rows_shown':limit,'rows_truncated':True,'rows_order':'group_columns_ascending','truncation_note':note}
def answer_view(result):
 view={k:v for k,v in result.items() if k!='sql'}
 return limit_rows(view)
class MetricsAgent:
 def __init__(self,project,out=None,model=None,answer_prompt=None):
  self.project=Path(project).resolve();self.catalog=read(self.project/'catalog.json');self.scope=read(self.project/'scope.json');self.data=read(self.project/'dataset.json')
  self.out=Path(out) if out else self.project/'runs';self.model=model
  self.active_catalog=[{k:v for k,v in item.items() if k!='sources'} for item in self.catalog] if self.data.get('grain_version')=='w05-verified-person-and-unresolved-source-1' else self.catalog
  self.answer_prompt=Path(answer_prompt) if answer_prompt else ROOT/'product/w03_answer_prompt.txt'
 def ask(self,question,history=None):
  if not isinstance(question,str) or not question.strip() or len(question)>6000:raise ValueError('QUESTION_INVALID')
  from .engine import query_worker
  folder=self.out/str(uuid.uuid4());start=time.monotonic()
  record_guard=getattr(self,'record_guard',None)
  writer=getattr(self,'record_writer',dump)
  notify=getattr(self,'record_status',None)
  usage={};accounted=0;failures=[]
  if record_guard is None:folder.mkdir(parents=True,exist_ok=False)
  def write_record(path,record):
   nonlocal accounted
   # Usage belongs to the executed request, even when optional diagnostics are unavailable.
   if path.name.endswith('-trace.json'):
    observed=record.get('usage') or {}
    if observed:accounted+=1
    for key in ('prompt_tokens','completion_tokens','total_tokens'):
     value=observed.get(key)
     if type(value) in (int,float):usage[key]=usage.get(key,0)+value
   if record_guard is None:
    writer(path,record)
    return
   try:
    view=record_guard(record)
   except Exception:
    if notify:notify(folder.name,path.name,'unconfirmed')
    failures.append({'file':path.name,'code':'LOG_PROJECTION_FAILED'})
    return
   try:writer(path,view)
   except Exception:
    if notify:notify(folder.name,path.name,'unconfirmed')
    failures.append({'file':path.name,'code':'DIAGNOSTIC_WRITE_FAILED'})
   else:
    if notify:notify(folder.name,path.name,'saved')

  write_record(folder/'dataset_snapshot.json',self.data)
  dimensions=read(self.project/'dimensions.json')
  values={k:v['values'] for k,v in dimensions['dimensions'].items() if v['kind']!='time' and len(v['values'])<=1000}
  dictionary_notice={k:{'total':len(v['values']),'omitted_from_prompt':True,'meaning':'完整字典在运行时校验；模型可以引用用户明确给出的值，不能猜值。'} for k,v in dimensions['dimensions'].items() if v['kind']!='time' and len(v['values'])>1000}
  available={**dimensions,'dimensions':{k:{field:value for field,value in v.items() if field!='values'} for k,v in dimensions['dimensions'].items()}}
  try:
   intent=call_json((ROOT/'product/w03_intent_prompt.txt').read_text(),{'question':question,'history':(history or [])[-6:],'customer_context':self.scope,'data_context':self.data,'catalog':self.active_catalog,'filter_values':values,'large_dictionary_notice':dictionary_notice,'available_dimensions':available},folder/'intent-trace.json',model=self.model,write_record=write_record)
   if intent.get('status') in ['clarify','unsupported']:
    if not isinstance(intent.get('reason'),str) or not intent['reason'].strip():raise ValueError('INTENT_REASON_REQUIRED')
    result={'status':intent['status'],'reason':intent['reason'],'intent':intent}
   elif intent.get('status')=='query':
    intent={k:intent.get(k,[]) for k in ['metrics','start','end','group_by','filters']}
    guard=getattr(self,'intent_guard',None)
    blocked=guard(intent) if guard else None
    result=blocked or query_worker(self.project,intent)
    if not blocked:result.setdefault('intent',intent)
    identity_metrics={'buyer_count','refund_buyer_count','new_member_count','first_buyer_count','monthly_buyer_count','monthly_repeat_buyer_count','monthly_repeat_rate','monthly_paid_buyer_count','monthly_paid_repeat_buyer_count','monthly_paid_repeat_rate','avg_buyer_value','purchase_frequency'}
    if result.get('status')=='ok' and self.data.get('grain_version')=='w05-verified-person-and-unresolved-source-1' and identity_metrics.intersection(intent['metrics']):
     result.update(status='partial',reason='当前统计含未决来源的独立财务桶，不能验收为精确自然人数或相关分母；金额和订单保留。',precise_person_total_acceptance='pending')
    project_result=getattr(self,'result_guard',None)
    if project_result:result=project_result(result)
    if record_guard:result['diagnostic_detail']='metadata_only'
    write_record(folder/'query_result.json',result)
    if result['status']=='ok':
     answer=call_json(self.answer_prompt.read_text(),{'question':question,'customer_context':self.scope,'data_context':self.data,'result':answer_view(result),'definitions':[x for x in self.active_catalog if x['id'] in intent['metrics']]},folder/'answer-trace.json',model=self.model,write_record=write_record)
     if not isinstance(answer.get('answer'),str):raise ValueError('ANSWER_TEXT_REQUIRED')
     result['answer']=answer['answer']
   else:raise ValueError('INTENT_STATUS_INVALID')
  except Exception as exc:
   result={'status':'error','code':getattr(exc,'code',str(exc) if isinstance(exc,ValueError) else type(exc).__name__),'reason':'本次调用未完成，不能把失败当成零。'}
  if self.data.get('grain_version')=='w05-verified-person-and-unresolved-source-1':result.update(precise_person_total_acceptance='pending',entity_semantics='verified_person_with_unresolved_source_buckets',data_version=self.data['id'],catalog_sha256=self.data['library_sha256'])
  result.update(question=question,trace_id=folder.name,elapsed_seconds=round(time.monotonic()-start,3),model_usage=usage,model_calls_with_usage=accounted)
  write_record(folder/'result.json',result)
  if failures:result['diagnostics']={'status':'degraded','failures':failures}
  return result
