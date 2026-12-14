"""Qinghe R1 registration scope and restricted facts."""
from copy import deepcopy
from datetime import date
from functools import cached_property
import re
import json,sys,subprocess,tempfile
from pathlib import Path

import duckdb
from fde_product.w05.contracts import Page
from fde_product.w06.service import ScopedService
from fde_product.w06.runtime import snapshot_context
from fde_product.w06.policy import denial, load_module

_v5 = load_module(Path(__file__).resolve().parents[1] / 'w05/integrated_service.py', 'qinghe_w06_v5_')
scoped_card_reference = load_module(Path(__file__).with_name('privacy.py'), 'w06_scoped_card_').scoped_card_reference
GENERIC_DOCS = {
    'contact':'12a4e903228fe26320508425f9a613b4054f208d947296bd656be1c982cbd51b',
    'identity':'a89f6bdd1f13cf6ed10f02a7f82f04473cfe3d2b9dafa9540330f08a189b0818',
    'operations':'21572c95b393a9f3171421d3081b56a27dd604e1a92014bac937500c1981c03d',
}

def review_required():
    return denial('POLICY_REVIEW_REQUIRED','公司级计算及结果披露仍待核定，本次未执行。')

PURCHASE_SCOPE = '最近有效购买日期和间隔天数仅取本次查询获准门店的有效订单。课程实验按公司口径判断沉睡条件和召回资格。'

def outside(identity):
    if identity.get('scope_level') == 'region':
        allowed = str(identity.get('region') or '本大区') + '辖内门店'
    else:
        allowed = '门店 ' + '、'.join(sorted(identity.get('store_ids') or ()))
    return denial('SCOPE_DENIED', f'当前账号仅可核对{allowed}登记的会员和授权范围内的记录。')


class VersionedCompanyService(_v5.IntegratedService):
    def token(self,request):
        scope=snapshot_context.get()
        if not scope:raise ValueError('W06_SNAPSHOT_CONTEXT_REQUIRED')
        return _v5.digest({'context':scope,'snapshot':super().token(request)})

class RegistrationScopedCompanyService(VersionedCompanyService):
    """P01: scope the target members BEFORE native MetricFlow calculations.

    Sales from every store still contribute to these members' company totals.
    The inherited W05 business rules, accepted finance and quarantine stay intact.
    """
    def __init__(self, context, stores):
        self.allowed = None
        super().__init__(context)  # Validate immutable finance / review correspondence.
        known_tiers=super().known_tiers()
        self.stores = frozenset(stores)
        self.allowed = frozenset(m for m,a in self.members.items()
                                 if self.stores.intersection(a['registered_stores']))
        self.members = {m:a for m,a in self.members.items() if m in self.allowed}
        self.policies = {m:p for m,p in self.policies.items() if m in self.allowed}
        self.mapping = [r for r in self.mapping if r['member_id'] in self.allowed]
        source_ids={sid for a in self.members.values() for sid in a['source_ids']}
        self.sources = {sid:v for sid,v in self.sources.items() if sid in source_ids}
        self.source_orders = {}  # Detail / qualification never disclose order rows.
        self.cards = {m:c for m,c in self.cards.items() if m in self.allowed}
        self.impact.members = {m:a for m,a in self.impact.members.items() if m in self.allowed}
        self.impact.mapping = {s:m for s,m in self.impact.mapping.items() if m in self.allowed}
        self.impact.sources_by_member = {m:s for m,s in self.impact.sources_by_member.items() if m in self.allowed}
        self.impact.last = {m:d for m,d in self.impact.last.items() if m in self.allowed}
        self.impact.quarantine = [q for q in self.impact.quarantine if q['member_id'] in self.allowed]
        self.cache = {'tiers':known_tiers}  # Public taxonomy is not a local-member existence test.
        self.unknown_store_count = 0

    def token(self, request):
        return _v5.digest({'parent':super().token(request),'registration_scope':sorted(self.stores)})

    def run_aggregate(self, intent, filters):
        if self.allowed is None:
            return super().run_aggregate(intent,filters)
        if intent['group_by'] != ['member']:
            raise ValueError('COURSE_EXPERIMENT_MEMBER_AGGREGATE_REQUIRED')
        # Authorization is separate from the public 50-value filter grammar.
        # A single bounded native query supports real regional data volumes.
        key=json.dumps([intent,filters,sorted(self.allowed)],sort_keys=True)
        if key not in self.cache:
            with tempfile.TemporaryDirectory(prefix='w06-scoped-aggregate-') as folder:
                inp,out=Path(folder)/'in.json',Path(folder)/'out.json'
                inp.write_text(json.dumps({'intent':intent,'filters':filters,'_all':True,'authorized_members':sorted(self.allowed)}))
                worker=Path(__file__).resolve().parents[2]/'tools/w05.py'
                done=subprocess.run([sys.executable,'-B',str(worker),'_query-worker','--input',str(inp),'--output',str(out),'--project',str(self.project)],capture_output=True,text=True,timeout=180)
                if done.returncode:raise ValueError('SCOPED_MEMBER_AGGREGATE_FAILED')
                self.cache[key]=json.loads(out.read_text())
        result=deepcopy(self.cache[key])
        if result['status']!='ok':return result
        column = result['columns'].index('member')
        if any(row[column] not in self.allowed for row in result['rows']):
            raise ValueError('SCOPED_AGGREGATE_ESCAPE')
        result['rows'].sort(key=lambda row:row[column])
        return result

    def last_dates(self, ref):
        if self.allowed is None:return super().last_dates(ref)
        key = 'recent:'+ref
        if key not in self.cache:
            with duckdb.connect(str(self.project/'data.duckdb'),read_only=True) as db:
                self.cache[key] = dict(db.execute("select member_id,max(ordered_at) from raw_orders where member_id in (select unnest(?)) and ordered_at<? and status='paid' and paid_cents>refund_cents group by member_id",[sorted(self.allowed),ref]).fetchall())
        return self.cache[key]

    def registered_dates(self):
        if self.allowed is None:return super().registered_dates()
        if 'registered' not in self.cache:
            with duckdb.connect(str(self.project/'data.duckdb'),read_only=True) as db:
                self.cache['registered'] = dict(db.execute('select member_id,registered_at from raw_members where member_id in (select unnest(?)) and registered_at is not null',[sorted(self.allowed)]).fetchall())
        return self.cache['registered']

class CustomerScopedService(_v5.IntegratedService, ScopedService):
    def __init__(self, context):
        # Loading registration and order provenance needs no company purchase assessment.
        ScopedService.__init__(self, context)
        self.context = context
        self.scoped_companies = {}

    def scoped_company(self, stores):
        key = tuple(sorted(stores))
        if key not in self.scoped_companies:
            self.scoped_companies[key] = RegistrationScopedCompanyService(self.context,key)
        return self.scoped_companies[key]

    @staticmethod
    def scope_projection(value, stores):
        """Minimize registration relationships; company qualification is explicitly granted."""
        def walk(v):
            if isinstance(v,list):return [walk(x) for x in v]
            if not isinstance(v,dict):return v
            out={k:walk(x) for k,x in v.items()}
            for key in ('registered_stores',):
                if isinstance(v.get(key),list):
                    out[key]=sorted(set(v[key]).intersection(stores))
                    if set(v[key])-stores:out['registration_visibility']='partial'
            for key in ('registered_store','reg_shop'):
                if key in out:
                    raw=out[key]
                    # Source fields are envelopes, not just scalar store IDs.
                    # Preserve genuine missing values; omit known out-of-scope
                    # relationships without relabelling them as missing evidence.
                    value=raw.get('normalized') if isinstance(raw,dict) else raw
                    if value is not None and value not in stores and not (isinstance(value,str) and value.strip() in {'','-','NULL','null','无'}):
                        out.pop(key)
                        out['registration_visibility']='hidden'
            return out
        return walk(deepcopy(value))

    @cached_property
    def company(self):
        return VersionedCompanyService(self.context)

    def requested_store_error(self, requested, identity):
        if not requested:
            return None
        known = self.existing_stores()
        allowed = identity['store_ids']
        if allowed is not None and requested.intersection(known).difference(allowed):
            return outside(identity)
        if requested.difference(known):
            return {'status':'not_found', 'code':'STORE_NOT_FOUND', 'missing_store_ids': sorted(requested.difference(known)), 'member_ids':[],
                    'reason':'未能匹配所请求的门店，请确认门店名称或编号。'}
        return None

    def project_purchase_dates(self, result, stores):
        """Change disclosed facts only, after company eligibility and snapshot validation."""
        rows = list(result.get('members', ()))
        for partition in result.get('review_records', {}).values():
            rows.extend(partition)
        if 'last_effective_purchase' in result:
            rows.append(result)
        impact = result.get('query_impact', {})
        impacts = [*impact.get('member_impacts', ()), *impact.get('local_impacts', ())]
        member_ids = {row['member_id'] for row in rows + impacts}
        if not member_ids:
            return
        ref = date.fromisoformat(result.get('reference_date') or impact.get('reference_date')
                                 or result['query']['reference_date'])
        with duckdb.connect(str(self.project / 'data.duckdb'), read_only=True) as db:
            dates = dict(db.execute(
                """select member_id, cast(max(ordered_at) as date)
                   from raw_orders
                   where member_id in (select unnest(?)) and store_id in (select unnest(?))
                     and ordered_at < ? and status = 'paid' and paid_cents > refund_cents
                   group by member_id""",
                [sorted(member_ids), sorted(stores), ref],
            ).fetchall())

        for row in rows:
            latest = dates.get(row['member_id'])
            row['last_effective_purchase'] = latest.isoformat() if latest else None
            row['dormant_days'] = (ref - latest).days if latest else None
            row['last_purchase_scope'] = PURCHASE_SCOPE
        for item in impacts:
            latest = dates.get(item['member_id'])
            item['last_known_effective_purchase'] = latest.isoformat() if latest else None
            item['last_purchase_scope'] = PURCHASE_SCOPE
            # Company-level uncertainty can be cited by issue and source. An order's
            # date, raw record and amounts require a known authorized transaction store.
            for index, record in enumerate(item['records']):
                raw = record.get('raw') or {}
                store = str(raw.get('shop_cd') or raw.get('store_id') or '').strip()
                if store not in stores:
                    item['records'][index] = {key: record[key] for key in
                        ('issue_id', 'source_file', 'source_row', 'affected_metrics',
                         'metric_windows', 'conclusion') if key in record}

    def scoped_cohort(self, args, identity):
        requested = set(args.get('store_ids') or [])
        if args.get('store_id'):
            requested.add(args['store_id'])
        problem = self.requested_store_error(requested, identity)
        if problem:
            return problem
        if identity['role'] == 'hq_member_ops':
            return self.company.cohort(args)
        stores = requested or set(identity['store_ids'])
        if not stores:
            return outside(identity)
        result = self.scoped_company(stores).cohort(args)
        result = self.scope_projection(result,stores)
        self.project_purchase_dates(result, stores)
        if result.get('status') in ('ok','partial'):
            result['query_impact']['scan_scope']='authorized_registered_member_quarantine_before_metric_filtering'
            result['store_scope']={'store_ids':sorted(stores),'mode':'account_scope','basis':'authorized_registered_members_company_calculation_course_experiment'}
            result['range_notice']={'store_query_omits_unknown_registration':True,'message':'仅计算辖内已知登记会员的公司口径；未知注册关系不归入本辖区，未披露全公司未知人数。'}
            result['scope_note']='课程合成数据实验：辖内登记会员的公司资格与汇总证据；不是客户正式授权，不允许实际触达。'
        return result

    @staticmethod
    def _scope_review(complete, scope, page, channel):
        """Project a fully classified, calculation-authorized set before counting or paging.
        
        No caller in the R1 production policy grants that calculation. Only registered
        members and classified fields enter this return value. Unowned batch issues
        and company-wide counters cannot be attributed to a restricted scope.
        """
        records = {kind:[] for kind in ('candidate','not_recommended','pending')}
        channels = {key:dict.fromkeys(('eligible','blocked','unknown'),0) for key in ('sms','telephone')}
        hits, blocked, excluded, pending = [], [], [], []
        attributes = {'tier':[], 'registered_at':[]}
        financial = 0
        visible = set()
        for kind, selected in records.items():
            for row in complete['review_records'][kind]:
                stores = sorted(set(row['registered_stores']) & scope)
                if not stores:
                    continue
                mid = row['member_id']
                visible.add(mid)
                evidence = {key:deepcopy(row[key]) for key in
                            ('identity_status','reasons','condition_confirmed','metric_condition_observed_match',
                             'metric_values','window','issue_ids','last_effective_purchase','dormant_days','comparison') if key in row}
                selected.append({**evidence,'member_id':mid,'registered_stores':stores,'disposition':kind})
                reasons = set(row['reasons'])
                if row['condition_confirmed']:
                    hits.append(mid)
                if row['identity_status']!='verified':
                    financial += 1
                if kind=='pending':
                    pending.append(mid)
                for attr in attributes:
                    if 'attribute_unknown:'+attr in reasons:
                        attributes[attr].append(mid)
                if 'verified_operational_exclusion' in reasons:
                    excluded.append(mid)
                    continue
                if 'explicit_selected_channel_restriction' in reasons:
                    blocked.append(mid)
                unresolved = reasons-{'explicit_selected_channel_restriction','contact_scope_unknown'}
                for key, counts in channels.items():
                    state = row['policy']['channels'][key]
                    bucket = 'blocked' if state=='blocked' else 'unknown' if unresolved or state=='unknown' else 'eligible'
                    counts[bucket] += 1

        totals = {kind:len(rows) for kind,rows in records.items()}
        total = totals['candidate']
        selected = records['candidate'][page.offset:page.offset+page.limit]
        end = page.offset + len(selected)
        impacts = [{'member_id':r['member_id'],'issue_ids':list(r['issue_ids'])}
                   for r in complete['query_impact']['member_impacts'] if r['member_id'] in visible]
        query = deepcopy(complete['query'])
        query.pop('page',None)
        batch = complete['snapshot_version']
        token = _v5.digest({'version':batch,'query':query,'authorized_registration_stores':sorted(scope),'projection':'r1-review-1'})
        coverage = complete['query_impact'].get('coverage_verified_for_request') is True
        dependencies_known = not complete['query_impact'].get('metric_dependency_unknown')
        return {'status':'partial' if pending or impacts or not coverage or not dependencies_known else 'ok',
                'presentation_scope':'authorized_registration_review','channel':channel,
                'result_scope':{'registration':'any_authorized_registration','eligibility_calculation':'internal_authorized_input',
                                'unassigned_evidence':'not_disclosed','population_complete':False},
                'query':query,'snapshot_version':batch,'coverage_complete':coverage,
                'review_records':records,
                'members':selected,'member_ids':[r['member_id'] for r in selected],
                'review_totals':{**totals,'reviewed_financial_objects':len(visible),'registration_unknown_separate':0},
                'blocked_members':blocked,'unknown_members':pending,'excluded_member_ids':excluded,
                'condition_hit_member_ids':hits,'condition_hit_count':len(hits),'operational_excluded_count':len(excluded),
                'attribute_pending_members':attributes,'financial_bucket_hits':financial,
                'registration_unknown_members':[],'channels':channels,'eligible_count':total if channel else None,
                'condition_analysis_count':None if channel else total,'actual_contact_authorized':False,
                'query_impact':{'member_impacts':impacts,'scope':'registered_members_only','unassigned_batch_gaps':'outside_authorized_scope','coverage_verified_for_request':coverage,'metric_dependencies_known':dependencies_known},
                'page':{'total':total,'returned':len(selected),'offset':page.offset,'limit':page.limit,
                        'next_offset':end if end<total else None,'complete':page.offset==0 and end==total,'snapshot_token':token}}

    def registration(self, mid, identity):
        return sorted(set(self.registered_stores(mid) or ()) & set(identity['store_ids']))

    def local_order_summary(self, mid, stores):
        # Raw record totals include cancellations; they are not completed purchases
        # or company qualification. Empty sums stay unknown rather than invented zero.
        with duckdb.connect(str(self.project/'data.duckdb'),read_only=True) as db:
            count,paid,refund=db.execute('select count(*),sum(paid_cents),sum(refund_cents) from raw_orders where member_id=? and store_id in (select unnest(?))',[mid,list(stores)]).fetchone()
        return {'order_count':count,'recorded_paid_cents':paid,'recorded_refund_cents':refund}

    def scoped_detail(self, args, identity):
        if identity['role']=='hq_member_ops':
            return self.company.detail(args)
        mid = args['member_id']
        stores = self.registration(mid,identity)
        if not stores:
            return outside(identity)
        requested=set(args.get('query',{}).get('store_ids') or [])
        if args.get('query',{}).get('store_id'):requested.add(args['query']['store_id'])
        problem = self.requested_store_error(requested, identity)
        if problem:
            return problem
        display_stores = requested or set(identity['store_ids'])
        if not display_stores.intersection(stores):
            return outside(identity)
        result = self.scoped_company(display_stores).detail(args)
        result = self.scope_projection(result, display_stores)
        if result.get('status') not in ('error','unsupported','not_found'):
            # The inherited same-query detail exposes recency_condition; preserve
            # the teacher's explicit dormancy field without inventing a result.
            if 'dormancy_condition' not in result:
                days=args.get('query',{}).get('dormant_days')
                age=result.get('dormant_days')
                result['dormancy_condition']={'threshold_days':days,'operator':'gte','matches':age>=days if age is not None and days is not None else None,'scope':'company_effective_purchase_for_authorized_member'}
            result['dormancy_condition']['scope'] = 'company_effective_purchase_for_authorized_member'
            result['scope_note'] = '本次仅作课程合成数据复核，实际触达未授权。'
            self.project_purchase_dates(result, display_stores)
            result['local_consumption'] = self.local_order_summary(mid, sorted(display_stores))
            result['order_scope']=('本店' if len(identity['store_ids'])==1 else '辖内门店')+'订单记录；包含取消记录，非成交订单指标；不等于公司口径消费。'
        return result

    def scoped_relations(self,args,identity):
        if identity['role']=='hq_member_ops':
            return self.company.relations(args)
        mid = args['member_id']
        stores = self.registration(mid,identity)
        if not stores:
            return outside(identity)
        result = {'member_id':mid,'registered_stores':stores,
                  'card_scope':'仅显示辖内登记会员的卡代号、来源文件和行号、账面接纳或隔离状态。卡所属门店和实际可用状态均未知，不能据此推断订单用卡。',
                  'source_scope':'课程实验获准的最小来源账户关联证据，保留原定位与未知。'}
        page = Page.model_validate(args.get('page',{}))
        predicate = ' from raw_orders where member_id=? and store_id in (select unnest(?))'
        params = [mid,identity['store_ids']]
        with duckdb.connect(str(self.project/'data.duckdb'),read_only=True) as db:
            total = db.execute('select count(*)'+predicate,params).fetchone()[0]
            cur = db.execute('select order_id,store_id,ordered_at,status,gross_cents,paid_cents,refund_cents,quantity,channel'+predicate+' order by ordered_at,order_id limit ? offset ?',params+[page.limit,page.offset])
            columns = [col[0] for col in cur.description]
            orders = [{k:str(v) if hasattr(v,'isoformat') else v for k,v in zip(columns,row)} for row in cur.fetchall()]
            accepted_cards={row[0] for row in db.execute('select card_id from raw_cards where member_id=?',[mid]).fetchall()}
        for order in orders:
            source = self.source_orders[order['order_id']]
            order['provenance']={k:source[k] for k in ('source_id','source_file','source_row')}
        end = page.offset+len(orders)
        accounts=[]
        for sid in self.members[mid]['source_ids']:
            source=self.sources[sid]
            minimal={k:deepcopy(source[k]) for k in ('source_id','source_system','system','source_file','source_row','member_id','identity_status','registered_store') if k in source}
            value=minimal.get('registered_store')
            if value is not None and value not in identity['store_ids']:
                minimal.pop('registered_store',None)
                minimal['registration_visibility']='hidden'
            else:
                minimal['registered_store']=value
                minimal['registration_visibility']='unknown' if value is None else 'visible'
            accounts.append(minimal)
        cards = []
        for card in self.cards.get(mid, []):
            number = card['raw'].get('card_no')
            financial_status = 'unknown'
            if isinstance(number, str) and number.strip() not in ('', '-', 'NULL', '无'):
                financial_status = 'accepted_w04_card' if 'CRM:' + number in accepted_cards else 'quarantined_w04_card'
            cards.append(scoped_card_reference(identity['account_id'], card.get('source_file'),
                                               card.get('source_row'), financial_status))
        return {**result,'status':'ok' if self.members[mid]['identity_status']=='verified' else 'unknown',
                'accounts':accounts,'cards':cards,'coverage':self.dataset['coverage'],
                'coverage_complete':False,'orders':orders,'order_scope':('仅含本店订单记录' if len(identity['store_ids'])==1 else '仅含辖内门店订单记录')+'，保留原交易状态；不包含跨辖区逐笔交易。',
                'page':{'total':total,'returned':len(orders),'offset':page.offset,'limit':page.limit,
                        'next_offset':end if end<total else None,'complete':page.offset==0 and end==total}}

    def scoped_knowledge(self,args,identity):
        result = super().scoped_knowledge(args,identity)
        for hit in result.get('hits',[]):
            source = hit['source']
            if GENERIC_DOCS.get(source['id']) != source['source_sha256']:
                return denial('TOOL_DENIED','当前仅开放已分类的通用业务知识。')
        return result

def create_service(context):
    return CustomerScopedService(context)
