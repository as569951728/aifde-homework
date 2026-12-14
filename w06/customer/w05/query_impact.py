"""Read-only impact of isolated transactions on a requested query.

This is a customer-side assessment component, not an alternative metric engine.
It inspects ALL isolated rows before metric filtering. It never estimates a
corrected amount, invents an account, or authorizes contact. Source loading must
verify the immutable batch manifest; accepted finance is never rewritten here.
"""
from collections import defaultdict
from datetime import date,datetime
import copy,hashlib
from fde_product.w05.contracts import CohortRequest

RULE_VERSION='qinghe-query-impact-20261201.2'
WINDOW_METRICS=set('order_count paid_order_count valid_order_count cancelled_order_count refund_order_count partial_refund_order_count full_refund_order_count payment_cents refund_cents net_sales_cents gross_cents discount_cents buyer_count refund_buyer_count selling_store_count valid_order_items avg_order_value avg_buyer_value purchase_frequency refund_amount_rate cancel_rate refund_order_rate discount_rate items_per_order'.split())
HISTORY_METRICS={'first_buyer_count','first_order_sales_cents','first_order_count','repeat_order_count'}
NON_ORDER_METRICS={'new_member_count'}
SUPPORTED_METRICS=WINDOW_METRICS|HISTORY_METRICS|NON_ORDER_METRICS

def day(value):
    if isinstance(value,date):return value
    for fmt in ('%Y-%m-%d','%Y/%m/%d','%Y-%m-%d %H:%M:%S'):
        try:return datetime.strptime(str(value),fmt).date()
        except ValueError:pass
    raise ValueError('INVALID_ORDER_DAY')

def cents(value):
    if isinstance(value,bool) or not (type(value) is int or isinstance(value,str) and value.isdigit()):raise ValueError('INVALID_ACCEPTED_CENTS')
    n=int(value)
    if n<0:raise ValueError('INVALID_ACCEPTED_CENTS')
    return n

def recency_matches(latest,request):
    if latest is None:return None
    age=(request.reference_date-latest).days
    return (request.dormant_days is None or age>=request.dormant_days) and (request.active_within_days is None or age<request.active_within_days)

class QueryImpactIndex:
    def __init__(self,snapshot):
        self.reference=day(snapshot['reference_date']);self.coverage=tuple(map(day,snapshot['coverage']))
        if len(self.coverage)!=2 or self.coverage[0]>=self.coverage[1]:raise ValueError('INVALID_COVERAGE')
        self.coverage_verified=snapshot.get('coverage_verified') is True
        self.version=snapshot['version'];self.members=copy.deepcopy(snapshot['members']);self.mapping={};self.sources_by_member=defaultdict(list)
        for row in snapshot['mapping']:
            sid=row['source_id']
            if sid in self.mapping:raise ValueError('DUPLICATE_SOURCE_MAPPING')
            mid=row['member_id'] or 'X'+hashlib.sha256(sid.encode()).hexdigest()[:24]
            if mid not in self.members:raise ValueError('MEMBER_CONTEXT_MISSING')
            self.mapping[sid]=mid;self.sources_by_member[mid].append(sid)
        self.last={};accepted_ids=set()
        for row in snapshot['orders']:
            sid=row['source_id'];mid=row['member_id'];oid=row['order_id']
            if sid not in self.mapping or self.mapping[sid]!=mid:raise ValueError('ACCEPTED_SOURCE_PROVENANCE_MISMATCH')
            if oid in accepted_ids:raise ValueError('DUPLICATE_ACCEPTED_ORDER')
            accepted_ids.add(oid)
            when=day(row['ordered_at']);paid,refund=cents(row['paid_cents']),cents(row['refund_cents'])
            if refund>paid or row['status'] not in ('paid','cancelled') or not self.coverage[0]<=when<self.coverage[1]:raise ValueError('INVALID_ACCEPTED_ORDER')
            if when<self.reference and row['status']=='paid' and paid>refund:self.last[mid]=max(when,self.last.get(mid,when))
        self.quarantine=[];seen=set();issue_ids=set()
        for source in snapshot['quarantine']:
            q=copy.deepcopy(source);key=(q['source_file'],q['source_row']);issue=q.get('issue_id')
            if type(q['source_row']) is not int or q['source_row']<1 or not q['source_file'] or not issue or key in seen or issue in issue_ids:raise ValueError('INVALID_OR_DUPLICATE_QUARANTINE_PROVENANCE')
            if q['order_id'] in accepted_ids or q.get('processing')!='quarantined':raise ValueError('QUARANTINE_ACCEPTED_OVERLAP')
            seen.add(key);issue_ids.add(issue);mid=self.mapping.get(q['source_id'])
            if q.get('member_id')!=mid:raise ValueError('QUARANTINE_MEMBER_PROVENANCE_MISMATCH')
            try:q['_day']=day(q.get('ordered_at'))
            except ValueError:q['_day']=None
            self.quarantine.append(q)

    def attribute_scope(self,mid,r):
        a=self.members[mid];stores=set(r.store_ids or ([r.store_id] if r.store_id else []));known=set(a.get('registered_stores',[]))
        if stores and not known:return 'registration_unknown'
        if stores and not stores&known:return 'outside'
        if r.tiers and a.get('tier') is not None and a['tier'] not in r.tiers:return 'outside'
        if (r.registered_from or r.registered_before) and a.get('registered_at'):
            registered=day(a['registered_at'])
            if r.registered_from and registered<r.registered_from or r.registered_before and registered>=r.registered_before:return 'outside'
        return 'included_or_attribute_pending'

    def assess(self,request):
        r=CohortRequest.model_validate(request)
        result={'status':'ok','reference_date':str(self.reference),'query':r.model_dump(mode='json'),
          'rule_version':RULE_VERSION,'snapshot_version':self.version,'scan_scope':'all_quarantined_rows_before_metric_filtering',
          'member_impacts':[],'batch_gaps':[],'registration_unknown_impact_members':[],'inspected_quarantine_count':len(self.quarantine),
          'quarantine_scope_complete':False,'population_complete':False,'corrected_amount_cents':None,'actual_contact_authorized':False,
          'scope':'quarantined_order_effects_on_requested_fields_only; not_final_cohort_or_business_confirmation'}
        if r.reference_date!=self.reference or r.unsupported_conditions:
            return {**result,'status':'unsupported','code':'REFERENCE_OR_CONDITION_NOT_SUPPORTED'}
        metrics={f.metric for f in r.metric_filters}
        if r.comparison:metrics.add(r.comparison.metric)
        unknown=sorted(metrics-SUPPORTED_METRICS)
        windows=[('current',r.start,r.end)]
        if r.comparison:windows.append(('baseline',r.comparison.baseline_start,r.comparison.baseline_end))
        recency=r.dormant_days is not None or r.active_within_days is not None
        coverage_ok=self.coverage_verified and all(self.coverage[0]<=a<b<=self.coverage[1] for _,a,b in windows)
        if recency:
            from datetime import timedelta
            coverage_ok=coverage_ok and self.coverage[1]>=r.reference_date and self.coverage[0]<=r.reference_date-timedelta(days=max(x for x in (r.dormant_days,r.active_within_days) if x is not None))
        affected=defaultdict(list);unknown_stores=set()
        for q in self.quarantine:
            when=q['_day'];mid=self.mapping.get(q['source_id']);metric_effects=set();used_windows=set()
            for name,a,b in windows:
                used=metrics if name=='current' else {r.comparison.metric}
                for metric in used:
                    if metric in WINDOW_METRICS and (when is None or a<=when<b):metric_effects.add(metric);used_windows.add(name)
                    if metric in HISTORY_METRICS and (when is None or self.coverage[0]<=when<b):metric_effects.add(metric);used_windows.add(name+'_with_prior_history')
            latest=self.last.get(mid) if mid else None
            could_be_effective=q.get('status')!='cancelled' and (when is None or when<r.reference_date)
            last_changed=bool(recency and could_be_effective and (when is None or latest is None or when>latest))
            predicate_changed=bool(last_changed and (when is None or latest is None or recency_matches(when,r)!=recency_matches(latest,r)))
            if not metric_effects and not last_changed:continue
            record={k:copy.deepcopy(v) for k,v in q.items() if k!='_day'}
            record.update(date_unknown=when is None,ordered_at=str(when) if when else None,affected_metrics=sorted(metric_effects),metric_windows=sorted(used_windows),last_purchase_may_change=last_changed,recency_predicate_may_change=predicate_changed,
              conclusion='potential_effect_pending_evidence; no_corrected_amount_inferred')
            if mid is None:
                result['batch_gaps'].append(record);continue
            scope=self.attribute_scope(mid,r)
            if scope=='outside':continue
            if scope=='registration_unknown':unknown_stores.add(mid);continue
            affected[mid].append(record)
        for mid,records in sorted(affected.items()):
            latest=self.last.get(mid);last_changed=any(x['last_purchase_may_change'] for x in records);predicate_changed=any(x['recency_predicate_may_change'] for x in records)
            known_miss=recency and recency_matches(latest,r) is False and not predicate_changed
            result['member_impacts'].append({'member_id':mid,'source_ids':sorted(self.sources_by_member[mid]),'issue_ids':sorted(x['issue_id'] for x in records),
               'affected_metrics':sorted({m for x in records for m in x['affected_metrics']}),'last_known_effective_purchase':str(latest) if latest else None,
               'last_purchase_may_change':last_changed,'recency_predicate_may_change':predicate_changed,
               'candidate_review_required':not known_miss,'identity_status':self.members[mid].get('identity_status'),
               'records':records,'meaning':'影响的是查询字段或判断依据；不等于已确认金额错误幅度或最终候选。'})
        result['registration_unknown_impact_members']=sorted(unknown_stores)
        result['metric_dependency_unknown']=unknown;result['coverage_verified_for_request']=coverage_ok
        result['quarantine_scope_complete']=not (unknown or not coverage_ok or result['member_impacts'] or result['batch_gaps'] or unknown_stores)
        result['status']='not_assessed' if unknown or not coverage_ok else 'ok' if result['quarantine_scope_complete'] else 'partial'
        return copy.deepcopy(result)

def guard_detail(detail,assessment):
    """Add financial safety to a supplied detail result; never grant permission.

    Caller must use an assessment for the exact requested fields/same snapshot.
    This adapter is intentionally separate from the immutable shared service.
    """
    out=copy.deepcopy(detail);mid=out['member_id']
    if out.get('reference_date',assessment['reference_date'])!=assessment['reference_date']:raise ValueError('DETAIL_IMPACT_REFERENCE_MISMATCH')
    local=copy.deepcopy([x for x in assessment['member_impacts'] if x['member_id']==mid])
    registration_pending=mid in assessment['registration_unknown_impact_members']
    assessed=assessment['status'] in ('ok','partial')
    safe=assessed and not local and not registration_pending
    out['recommendation_allowed']=bool(out.get('recommendation_allowed')) and safe
    decision=out.setdefault('recommendation_decision',{})
    decision.setdefault('conditions',{})['financial_evidence_complete']=safe
    decision['result']=out['recommendation_allowed'];out['actual_contact_authorized']=False
    out['query_impact']={'status':assessment['status'],'rule_version':assessment['rule_version'],'snapshot_version':assessment['snapshot_version'],
      'local_impacts':local,'registration_scope_pending':registration_pending,'batch_gaps':copy.deepcopy(assessment['batch_gaps']),'quarantine_scope_complete':assessment['quarantine_scope_complete'],'population_complete':False,
      'meaning':'批次无法归属的订单不虚挂到本会员；这里只检查指定字段的隔离影响，不替代完整圈选。'}
    if not safe:out['status']='unknown'
    followups=out.setdefault('follow_up_requirements',[])
    if registration_pending:
        item={'topic':'source_registration','owner':'老周协调补证；项目组核依据','member_id':mid,'question':'注册门店未知，先核来源账户注册关系，再判断本店范围及隔离影响；不以购买门店替代。'}
        if item not in followups:followups.append(item)
    if local:
        item={'topic':'quarantined_orders','owner':'项目组核依据；老周协调技术补证','issue_ids':sorted({i for x in local for i in x['issue_ids']}),'question':'按原问题号补可定位凭据，核验采用后在新批次重算对账；不直接改金额。'}
        if item not in followups:followups.append(item)
    for p in out.get('policy',{}).get('pending_verifications',[]):
        contact_routes={
          'CONTACT_TARGET_REQUIRES_REVIEW':('contact_target','核联系对象与号码归属，保留原文；核定前不推定本人或可联系。'),
          'CONTACT_TIMING_OR_CHANNEL_REQUIRES_REVIEW':('contact_timing_or_channel','核适用时间及渠道偏好；不能将周末、下班或微信线索当作联系许可。'),
          'CONTACT_SCOPE_HINT_REQUIRES_REVIEW':('contact_scope','核已有禁止的适用范围与时效；取得有效依据前不解除原限制。'),
        }
        if p.get('reason') in contact_routes:
            topic,question=contact_routes[p['reason']]
            item={'topic':topic,'owner':'小林协调业务核定；项目组登记依据','source_ids':[p['source_id']],'review_id':p.get('review_id'),'quote':p.get('quote'),'question':question}
            if item not in followups:followups.append(item)
        if p.get('reason')=='FINANCIAL_NOTE_REQUIRES_RECONCILIATION':
            item={'topic':'financial_note','owner':'项目组先核资料；老周协调补证','source_ids':[p['source_id']],'review_id':p.get('review_id'),'quote':p.get('quote'),'question':'先核原单/小票，再补可定位证据；备注不作为订单或正确金额。'}
            if item not in followups:followups.append(item)
    return out
