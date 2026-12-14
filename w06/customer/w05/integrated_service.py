"""Qinghe read-only service: native metrics plus evidence-aware review partitions."""
import copy,hashlib,importlib.util,json
from pathlib import Path
from fde_product.w05.service import Service
from fde_product.w05.contracts import CohortRequest
from fde_product.w05.records import read_json,read_csv,sha
from fde_product.w05.semantics import follow_up_requirements
_path=Path(__file__).with_name('query_impact.py')
_spec=importlib.util.spec_from_file_location('qinghe_impact_'+sha(_path),_path)
_impact=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_impact)
QueryImpactIndex,guard_detail=_impact.QueryImpactIndex,_impact.guard_detail

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

class IntegratedService(Service):
 def __init__(self,context):
  super().__init__(context)
  prepared=self.state.parent;review=read_json(self.state/'extension-review_manifest.json')
  quarantine=read_json(self.state/'extension-quarantine.json');cases=read_json(self.state/'extension-case_register.json')['technical']
  if sha(self.state/'extension-quarantine.json')!=review['outputs']['quarantine.json']:raise ValueError('REVIEW_QUARANTINE_VERSION_MISMATCH')
  if review['source_hashes']!=read_json(prepared/'cleaned/manifest.json')['source_sha256']:raise ValueError('REVIEW_RAW_VERSION_MISMATCH')
  if sha(prepared/'cleaned/orders.csv')!=self.dataset['sha256']['orders.csv']:raise ValueError('PREPARED_ORDERS_CHANGED')
  issues={(x['source_file'],x['source_row']):x for x in cases}
  counts=self.manifest['reconciliation']['orders']
  if len(issues)!=len(cases) or len(quarantine)!=counts['CRM_quarantined']+counts['POS_quarantined']:raise ValueError('QUARANTINE_REVIEW_SCOPE_MISMATCH')
  for q in quarantine:
   c=issues[(q['source_file'],q['source_row'])]
   if any(c[k]!=q[k] for k in ['order_id','source_id','raw']):raise ValueError('QUARANTINE_CASE_PROVENANCE_MISMATCH')
   q.update(issue_id=c['id'],ordered_at=q['raw']['ord_tm'],member_id=q['member_id'] or None)
  dates=self.registered_dates();members={m:{**a,'registered_at':str(dates[m]) if m in dates else None} for m,a in self.members.items()}
  orders=[{**r,'source_id':self.source_orders[r['order_id']]['source_id']} for r in read_csv(prepared/'cleaned/orders.csv')]
  self.batch_version=digest({'inputs':sha(prepared/'prepared-inputs.json'),'state':sha(self.state/'manifest.json'),'dataset':sha(self.project/'dataset.json')})
  self.impact=QueryImpactIndex({'version':self.batch_version,'reference_date':self.dataset['reference_date'],'coverage':self.dataset['coverage'],
    'coverage_verified':True,'members':members,'mapping':self.mapping,'orders':orders,'quarantine':quarantine})
  if self.last_dates(self.dataset['reference_date'])!=self.impact.last:raise ValueError('SERVICE_PURCHASE_SNAPSHOT_MISMATCH')

 def schemas(self):
  schemas=copy.deepcopy(super().schemas())
  for tool in schemas:
   f=tool['function']
   if f['name']=='member_cohort':f['description']+=' 已检查隔离订单影响：未达门槛但存在相关缺证的对象仍保留待核；未知来源单独作为批次缺口。三类记录在 review_records。建议前 get_member 必须携带本次 query 和 page.snapshot_token。'
   if f['name']=='get_member':
    q=CohortRequest.model_json_schema();defs=q.pop('$defs',{})
    f['parameters']['$defs']=defs;f['parameters']['properties'].update(query=q,snapshot_token={'type':'string','minLength':1})
    f['description']='查看会员事实和核查依据。生成建议时必须带入 member_cohort 的完整 query 与 page.snapshot_token，同一参考日、渠道、快照；缺上下文只能查看事实，不可据此推荐。'
  return schemas

 def token(self,r):
  q=r.model_dump(mode='json');q.pop('page',None)
  return digest({'snapshot':self.batch_version,'query':q})

 def cohort(self,args):
  r=CohortRequest.model_validate(args)
  assessment=self.impact.assess(args)
  base=super().cohort(args)
  if base['status'] not in ('ok','partial'):return base
  if assessment['status'] not in ('ok','partial'):
   return {'status':'unsupported','code':'QUERY_IMPACT_NOT_ASSESSED','member_ids':[],'query_impact':assessment,'actual_contact_authorized':False}
  aggregate=self.compared(r) if r.comparison else self.aggregates(r)
  idx=aggregate['columns'].index('member')
  values={row[idx]:{k:v for k,v in zip(aggregate['columns'],row) if k!='member'} for row in aggregate['rows']}
  matching=set(values);impacts={x['member_id']:x for x in assessment['member_impacts']}
  review={m for m,x in impacts.items() if x['candidate_review_required']}
  universe=matching|review|set(assessment['registration_unknown_impact_members'])
  if review-matching:
   intent=self.aggregate_intent(r)
   if r.comparison and r.comparison.metric not in intent['metrics']:intent['metrics'].append(r.comparison.metric)
   raw=self.run_aggregate(intent,[])
   if raw['status']!='ok':return {**raw,'member_ids':[]}
   i=raw['columns'].index('member')
   for row in raw['rows']:
    if row[i] in review-matching:values[row[i]]={k:v for k,v in zip(raw['columns'],row) if k!='member'}
  stores=set(r.store_ids or ([r.store_id] if r.store_id else []));last=self.last_dates(str(r.reference_date));registered=self.registered_dates()
  days=[d for d in [r.dormant_days,r.active_within_days] if d is not None];recency=bool(days);coverage=self.covered(r.reference_date,max(days)) if days else True
  records={'candidate':[],'not_recommended':[],'pending':[]};unknown_store=[];excluded=[];blocked=[];hits=[];unresolved=[]
  channels={c:{'eligible':0,'blocked':0,'unknown':0} for c in ['telephone','sms']};pending_attributes={'tier':[],'registered_at':[]}
  for mid in sorted(universe):
   a=self.members[mid];p=self.policies[mid];impact=impacts.get(mid);latest=last.get(mid);age=(r.reference_date-latest).days if latest else None
   if stores and a['registered_stores'] and not stores.intersection(a['registered_stores']):continue
   attrs=self.attribute_state(r,mid,a,registered)
   if attrs is None:continue
   recency_miss=(r.dormant_days is not None and age is not None and age<r.dormant_days) or (r.active_within_days is not None and ((age is not None and age>=r.active_within_days) or (age is None and coverage)))
   if recency_miss and not (impact and impact['recency_predicate_may_change']):continue
   if stores and not a['registered_stores']:
    unknown_store.append(mid);continue
   if mid not in matching and mid not in review:continue
   financial_pending=bool(impact);member_excluded=p['member_excluded'] or p['all_source_accounts_excluded']
   pending=bool(attrs or a['identity_status']!='verified' or p['pending_verifications'] or financial_pending or mid not in matching or recency and (latest is None or not coverage))
   state=self.channel_state(p,r.channel)
   disposition='not_recommended' if member_excluded or state=='blocked' else 'pending' if pending or state=='unknown' else 'candidate'
   if member_excluded:excluded.append(mid)
   elif state=='blocked':blocked.append(mid)
   if a['identity_status']!='verified':unresolved.extend(a['source_ids'])
   for attr in attrs:pending_attributes[attr].append(mid)
   for channel in channels:
    st=self.channel_state(p,channel)
    if not member_excluded:channels[channel]['blocked' if st=='blocked' else 'unknown' if pending or st=='unknown' else 'eligible']+=1
   if mid in matching and not attrs and not financial_pending and not recency_miss and (not recency or latest is not None and coverage) and a['identity_status']=='verified':hits.append(mid)
   reasons=[]
   if member_excluded:reasons.append('verified_operational_exclusion')
   if state=='blocked':reasons.append('explicit_selected_channel_restriction')
   if a['identity_status']!='verified':reasons.append('identity_unresolved')
   if p['pending_verifications']:reasons.append('operational_evidence_pending')
   if state=='unknown':reasons.append('contact_scope_unknown')
   if attrs:reasons.extend('attribute_unknown:'+x for x in attrs)
   if financial_pending:reasons.append('quarantined_order_evidence_pending')
   if recency and (latest is None or not coverage):reasons.append('recent_purchase_evidence_pending')
   records[disposition].append({'member_id':mid,'identity_status':a['identity_status'],'source_ids':a['source_ids'],
    'metric_values':values.get(mid,{}),'metric_condition_observed_match':mid in matching,'condition_confirmed':mid in hits,
    'window':{'start':str(r.start),'end_exclusive':str(r.end)},'last_effective_purchase':str(latest) if latest else None,'dormant_days':age,
    'registered_stores':a['registered_stores'],'disposition':disposition,'reasons':reasons,'issue_ids':impact['issue_ids'] if impact else [],
    'policy':copy.deepcopy(p),'actual_contact_authorized':False,**({'comparison':aggregate.get('comparison',{}).get(mid)} if r.comparison else {})})
  eligible=[x['member_id'] for x in records['candidate']];unknown=[x['member_id'] for x in records['pending']]
  selected=records['candidate'][r.page.offset:r.page.offset+r.page.limit];total=sum(len(v) for v in records.values());token=self.token(r)
  base.update(status='partial' if unknown or unknown_store or assessment['batch_gaps'] or not coverage else 'ok',
    member_ids=[x['member_id'] for x in selected],members=copy.deepcopy(selected),unknown_members=unknown,blocked_members=blocked,excluded_member_ids=excluded,
    condition_hit_member_ids=hits,condition_hit_count=len(hits),operational_excluded_count=len(excluded),unresolved_sources=sorted(set(unresolved)),
    channels=channels,eligible_count=len(eligible) if r.channel else None,condition_analysis_count=len(eligible) if not r.channel else None,
    registration_unknown_members=unknown_store,attribute_pending_members=pending_attributes,review_records=records,query_impact=assessment,
    financial_bucket_hits=sum(x['identity_status']!='verified' for rows in records.values() for x in rows),
    review_totals={'reviewed_financial_objects':total,'candidate':len(eligible),'not_recommended':len(records['not_recommended']),'pending':len(unknown),
      'denominator':'three_disjoint_review_partitions; not_all_sources_or_exact_natural_people','registration_unknown_separate':len(unknown_store),'unassigned_batch_gap_orders':len(assessment['batch_gaps'])},
    query=r.model_dump(mode='json'),snapshot_version=self.batch_version,population_complete=False,actual_contact_authorized=False,
    page={'total':len(eligible),'returned':len(selected),'offset':r.page.offset,'limit':r.page.limit,'next_offset':r.page.offset+len(selected) if r.page.offset+len(selected)<len(eligible) else None,'complete':r.page.offset==0 and len(selected)==len(eligible),'snapshot_token':token})
  base.setdefault('result_scope',{})['financial_quarantine_review']='assessed_before_metric_filtering; below_threshold_related_objects_retained_for_review'
  base['result_scope']['condition_hit_count']='confirmed_on_accepted_data_and_no_relevant_known_quarantine; not_complete_population'
  return copy.deepcopy(base)

 def detail(self,args):
  mid=args['member_id']
  if 'query' not in args or 'snapshot_token' not in args:
   out=super().detail({k:v for k,v in args.items() if k not in ('query','snapshot_token')})
   if out.get('status') in ('not_found','unsupported'):return out
   out['recommendation_allowed']=False;out['recommendation_decision']['result']=False
   out['recommendation_decision']['conditions']['exact_cohort_context_present']=False
   out['context_required']='member_cohort.query + page.snapshot_token';out['presentation_scope']='facts_only_no_query_recommendation'
   return out
  r=CohortRequest.model_validate(args['query'])
  if args['snapshot_token']!=self.token(r):return {'status':'error','code':'QUERY_SNAPSHOT_MISMATCH','member_id':mid,'recommendation_allowed':False}
  for name in ('channel','reference_date','dormant_days'):
   expected=str(r.reference_date) if name=='reference_date' else getattr(r,name)
   if name in args and args[name]!=expected:return {'status':'error','code':'DETAIL_QUERY_CONTEXT_MISMATCH','member_id':mid,'recommendation_allowed':False}
  cohort=self.cohort(args['query'])
  if cohort['status'] not in ('ok','partial'):return {**cohort,'member_id':mid,'recommendation_allowed':False}
  a=self.members.get(mid)
  if not a:return {'status':'not_found','member_id':mid,'recommendation_allowed':False}
  rows={x['member_id']:x for group in cohort['review_records'].values() for x in group};row=rows.get(mid)
  disposition=row['disposition'] if row else 'registration_unknown' if mid in cohort['registration_unknown_members'] else 'outside_conditions'
  p=self.policies[mid];state=self.channel_state(p,r.channel);latest=self.last_dates(str(r.reference_date)).get(mid)
  allowed=disposition=='candidate' and r.channel is not None
  decision={'scope':'same_query_and_snapshot_cohort_decision','operator':'all','conditions':{'same_query_snapshot':True,'candidate_disposition':disposition=='candidate','channel_specified':r.channel is not None},'result':allowed,'actual_contact_authorized':False}
  out={'status':'unknown' if disposition in ('pending','registration_unknown') else 'ok','member_id':mid,'attributes':copy.deepcopy(a),'policy':copy.deepcopy(p),
    'last_effective_purchase':str(latest) if latest else None,'dormant_days':(r.reference_date-latest).days if latest else None,
    'reference_date':str(r.reference_date),'recommendation_allowed':allowed,'recommendation_decision':decision,'cohort_disposition':disposition,
    'metric_values':row['metric_values'] if row else {},'recency_condition':cohort['recency_condition'],
    'query':r.model_dump(mode='json'),'snapshot_token':self.token(r),'snapshot_version':self.batch_version,
    'recommendation_context':{'channel':r.channel,'identity':a['identity_status'],'tier':a['tier']},'presentation_scope':'same_query_verified_cohort_context',
    'follow_up_requirements':follow_up_requirements(a,[self.sources[s] for s in a['source_ids']],p,state),'actual_contact_authorized':False}
  return guard_detail(out,cohort['query_impact'])
