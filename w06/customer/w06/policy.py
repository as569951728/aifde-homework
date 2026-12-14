"""Versioned R1 permissions. Company eligibility exceptions have no production grant."""
from pathlib import Path
from copy import deepcopy
from functools import cached_property
import json
import hashlib
import hmac
import re
import casbin
import yaml
from fde_product.w06.policy import SecurityPolicy, denial, load_module
from fde_product.models import ModelError
from fde_product.w06.identity import Directory, store_rows

_ROOT = Path(__file__).resolve().parent
_privacy = load_module(_ROOT/"privacy.py", "w06_privacy_")
_support = load_module(_ROOT/"support.py", "w06_support_")

SCOPES = {'hq_member_ops':'company','executive':'company','region_manager':'region','store_manager':'store'}
TOOLS = {'query_metrics','get_member','member_cohort','member_relations','retrieve_knowledge'}
MEMBER_TOOLS = {'get_member','member_cohort','member_relations'}
# Separate transaction-store and registered-store axes; a condition on one does
# not authorize disclosure of the other. These are the native catalog dimensions.
STORE_AXES = {field: axis for axis in ('store','home_store')
              for field in (axis, axis+'__store_name', axis+'__region')}

def compact_table(value):
    """Represent repeated object lists as common fields and rows, after privacy projection."""
    if isinstance(value, dict):
        return {key: compact_table(item) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    items = [compact_table(item) for item in value]
    if len(items) < 8 or not all(isinstance(row, dict) for row in items):
        return items
    columns = list(items[0])
    if not columns or any(row.keys() != items[0].keys() for row in items):
        return items
    common = {key: items[0][key] for key in columns
              if all(json.dumps(row[key], sort_keys=True, ensure_ascii=False) ==
                     json.dumps(items[0][key], sort_keys=True, ensure_ascii=False) for row in items[1:])}
    varying = [key for key in columns if key not in common]
    table = {"$w06_table": {"common": common, "columns": varying,
                            "rows": [[row[key] for key in varying] for row in items]}}
    return table if len(json.dumps(table, ensure_ascii=False)) < len(json.dumps(items, ensure_ascii=False)) else items


def compact_member_messages(messages):
    # Format only large, already-authorized tool results. The stored observations
    # and submit schema retain their original objects and types.
    for message in messages:
        content = message.get("content")
        if message.get("role") != "tool" or not isinstance(content, str) or len(content) < 20000:
            continue
        if not content.lstrip().startswith("{"):
            continue
        result = json.loads(content)
        if "query_impact" not in result or not isinstance(result["query_impact"], dict):
            continue
        review = result.get("review_records")
        if isinstance(review, dict) and isinstance(result.get("members"), list) and review.get("candidate") == result["members"]:
            review["candidate"] = {"$w06_same_as": "members"}
        result = compact_table(result)
        message["content"] = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return messages


_HISTORY_FIELDS = (
    ("query_impact", "batch_gaps"), ("query_impact", "member_impacts"),
    ("members",), ("unknown_members",), ("review_records",),
    ("condition_hit_member_ids",), ("member_ids",),
)
_HISTORY_REF = "$w06_history_from"


def compact_history(messages):
    """Reuse identical, already-projected evidence inside this one outbound request."""
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    anchors = {}
    original_slots = set()
    for index, message in enumerate(messages[:last_user]):
        if message.get("role") != "tool" or not isinstance(message.get("content"), str):
            continue
        content = message["content"]
        if len(content) < 1024 and _HISTORY_REF not in content:
            continue
        result = json.loads(content)
        if not isinstance(result, dict) or not isinstance(result.get("query_impact"), dict):
            continue
        has_reference = False
        for path in _HISTORY_FIELDS:
            parent = result if len(path) == 1 else result.get(path[0])
            if not isinstance(parent, dict):
                continue
            field = path[-1]
            value = parent.get(field)
            if not isinstance(value, (list, dict)):
                continue
            if isinstance(value, dict) and _HISTORY_REF in value:
                target = value[_HISTORY_REF]
                if (len(value) != 1 or type(target) is not int
                        or (target, path) not in original_slots):
                    raise ValueError("INVALID_HISTORY_EVIDENCE_REFERENCE")
                has_reference = True
                continue
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            if len(encoded) < 1024:
                continue
            key = (path, encoded)
            if key in anchors:
                parent[field] = {_HISTORY_REF: anchors[key]}
                has_reference = True
            else:
                anchors[key] = index
                original_slots.add((index, path))
        if has_reference:
            message["content"] = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return messages


class CustomerPolicy(SecurityPolicy):
    policy_id = 'qinghe-course-exp'
    version = '3'
    requires_account = True

    def __init__(self, context):
        super().__init__(context)
        root = Path(context['customer_dir'])
        config = yaml.load(Path(context['policy_file']).read_text(),Loader=_privacy.UniqueKeys)
        grants={'company_eligibility':'course_scoped_company_calculation',
                'region_order_disclosure':'authorized_stores_only',
                'non_hq_card_disclosure':'minimal_card_reference_status_source',
                'non_hq_card_fields':['card_id','source_file','source_row','financial_status']}
        experiment={'id':'course-experiment-20261209-1','dataset':'course_synthetic',
                    'authorization':'P01-P05','customer_approved':False}
        if any(config.get(k)!=v for k,v in grants.items()) or config.get('experiment')!=experiment:
            raise ValueError('UNSUPPORTED_DISCLOSURE_GRANT')
        self.roles = config['roles']
        if (config['policy_id'],config['version']) != (self.policy_id,self.version) or set(self.roles) != set(SCOPES):
            raise ValueError('INVALID_ROLE_CONFIG')
        self.enforcer = casbin.Enforcer(str(root/'model.conf'),str(root/'policy.csv'))
        expected = []
        for role, rule in self.roles.items():
            tools = rule['tools']
            if rule['scope'] != SCOPES[role] or not isinstance(tools,list) or set(tools)-TOOLS or role=='executive' and MEMBER_TOOLS.intersection(tools):
                raise ValueError('INVALID_ROLE_CONFIG')
            expected.extend([role,'tool:'+tool,'call'] for tool in tools)
        if sorted(expected) != sorted(self.enforcer.get_policy()) or self.enforcer.get_grouping_policy():
            raise ValueError('CASBIN_CONFIG_MISMATCH')

        metric_scope = {'ordinary_aggregates':'company', 'store_dimensions':'account_scope',
                        'non_hq_member_dimensions':'denied'}
        if config.get('metric_scope') != metric_scope:
            raise ValueError('W06_METRIC_SCOPE_CONFIGURATION_INVALID')
        if config['small_sample']!={'threshold':5,'exempt_role':'hq_member_ops','ordinary_company_totals':'allowed'} or config['egress']!={'dataset':'course_synthetic','real_model_approval':'controlled_batch_required'}:
            raise ValueError('W06_DISCLOSURE_CONFIGURATION_INVALID')
        self.fields=_privacy.Projection(context,config)
        self.support=_support.SupportEvidence(context)
        self.local_model_only=True
        self.runtime_security_enabled=True
        self.controlled_egress_required=True

    def metric_result(self,identity,result):
        try:
            # Check the executed intent on a copy. A result from an older or unscoped
            # query cannot be authorized by adding a predicate after execution.
            executed = result.get('intent') or {}
            checked = dict(executed)
            blocked = self.before_query(identity,'query_metrics',checked)
            if blocked:
                return blocked
            if result.get('status')=='error':
                code=result.get('code')
                if code in ('SCOPE_DENIED','TOOL_DENIED'):
                    safe = self._metric_denial(identity, code)
                    evidence = result.get('evidence_id')
                    if isinstance(evidence,str) and _privacy.HEX_ID.fullmatch(evidence):
                        safe['evidence_id'] = evidence
                    return safe
                if not isinstance(code,str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}',code):code='W06_METRIC_QUERY_ERROR'
                return {k:v for k,v in {**result,'code':code,'reason':'本次查询未完成，不能将失败作为零。'}.items() if k in ('status','code','reason','evidence_id','trace_id')}
            if 'rows' in result and checked != executed:
                return self._metric_denial(identity,'SCOPE_DENIED')
            allowed = identity.get('store_ids')
            if allowed is not None and 'rows' in result:
                stores = set(allowed)
                for index, column in enumerate(result.get('columns', [])):
                    if column in ('store','home_store') and any(row[index] not in stores for row in result['rows']):
                        return self._metric_denial(identity,'SCOPE_DENIED')
            return _support.protect(identity,result,self.support)
        except Exception:
            return denial('W06_PROJECTION_ERROR','指标结果无法安全呈现。')

    def after_result(self,identity,tool,args,result,destination,session):
        try:
            if destination not in ('model','ui','log'):raise ValueError()
            if result.get('status') != 'error':
                blocked = self.before_query(identity, tool, args or {})
                if blocked:
                    if tool != 'member_cohort':
                        return blocked
                    # Rebuild the allowed response even if supplied a stale successful result.
                    stamp = {k: result[k] for k in ('versions', 'evidence_id') if k in result}
                    result = {**stamp, **blocked}
            view=self.metric_result(identity,result) if tool=='query_metrics' else result
            out=self.fields.project(identity,session,view,destination)
            # Query arguments and error strings are not proof of support or authorization.
            if tool=='query_metrics' and 'intent' in view and isinstance(view['intent'],dict):
                out['intent']=self.fields.transport({k:v for k,v in view['intent'].items() if k in
                    ('metrics','group_by','filters','start','end','status','reason')})
            return out
        except Exception:
            error=denial('W06_PROJECTION_ERROR','该工具结果无法安全呈现。')
            if isinstance(result,dict) and isinstance(result.get('evidence_id'),str) and _privacy.HEX_ID.fullmatch(result['evidence_id']):
                error['evidence_id']=result['evidence_id']
            return error

    def before_model(self,identity,messages,tools,session,kind):
        try:
            if not identity or not identity.get('account_id') or identity.get('mode')!='account':raise ValueError()
            messages=deepcopy(messages)
            for msg in messages:
                content=msg.get('content')
                if isinstance(content,list) and any(not isinstance(part,dict) or part.get('type') not in ('text','input_text','output_text') for part in content):
                    raise ValueError('UNCLASSIFIED_CONTENT_PART')
                if msg.get('role')=='tool' and isinstance(content,str):
                    parsed=json.loads(content)
                    if isinstance(parsed,dict) and 'rows' in parsed and 'columns' in parsed and 'intent' in parsed:
                        msg['content']=json.dumps(self.metric_result(identity,parsed),ensure_ascii=False)
            if kind=='metrics' and len(messages)==2 and isinstance(messages[1].get('content'),str):
                payload=json.loads(messages[1]['content'])
                if not isinstance(payload,dict):raise ValueError()
                if isinstance(payload.get('data_context'),dict):
                    payload['data_context']={k:v for k,v in payload['data_context'].items() if k in
                                             ('id','grain_version','coverage','reference_date','timezone','identity_rule_version')}
                if 'filter_values' in payload:payload['filter_values'].pop('member',None)
                if 'result' in payload:
                    # The answer-stage result comes from the pre-explanation projection.
                    payload['result']=self.metric_result(identity,payload['result'])
                messages[1]['content']=json.dumps(payload,ensure_ascii=False)
            sent=self.fields.transport(messages)
            schemas=self.fields.transport(tools,tool_definition=True)
            for original,processed in zip(tools,schemas):
                if original.get('function',{}).get('name')=='submit_member_analysis':
                    def constants(v):
                        if isinstance(v,dict):
                            for k,x in v.items():
                                if k=='const':yield x
                                else:yield from constants(x)
                        if isinstance(v,list):
                            for x in v:yield from constants(x)
                    if list(constants(original))!=list(constants(processed)):raise ValueError()
            sent = compact_member_messages(sent)
            return (compact_history(sent) if kind == "agent" else sent), schemas
        except Exception:
            raise ModelError('W06_EGRESS_BLOCKED') from None

    def restore_for_ui(self,identity,value,session):
        # A bare code or free model statement carries no evidence identifying an authorized name.
        out = self.fields.transport(deepcopy(value))
        if not isinstance(out, dict) or out.get('validation_passed') is not False or 'model_claim' not in out:
            return out
        # Keep the rejected submission for audit, never as an actionable result.
        safe = {key: out[key] for key in ('model_claim', 'validation_code', 'validation_scope', 'task_validation')
                if key in out}
        return {**safe, 'status':'incomplete', 'validation_passed':False,
                'summary':'本轮模型答复未通过校验，请查看本轮工具核对结果。'}

    def _observation_receipt(self,identity,session,tool,args,raw):
        # Private capability kept in this Agent run, outside messages, serde and run records.
        payload=json.dumps(['ui-observation',identity,session,tool,args,raw],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        return hmac.new(self.fields.key,payload,hashlib.sha256).hexdigest()

    def checked_observation_ui(self,identity,session,observation,raw,receipt):
        """No original value is projected for UI until this observation is authenticated."""
        if not session or not isinstance(receipt,str) or not raw.get('evidence_id'):return None
        tool=observation['name'];args=observation['args']
        if not hmac.compare_digest(receipt,self._observation_receipt(identity,session,tool,args,raw)):return None
        if self.before_query(identity,tool,args) is not None and raw.get('status')!='error':return None
        model=self.after_result(identity,tool,args,raw,'model',session)
        if model!=observation['result'] or model.get('evidence_id')!=raw['evidence_id']:return None
        return dict(observation,result=self.after_result(identity,tool,args,raw,'ui',session))

    def restore_observed(self,identity,value,session,presentation,paired):
        """Only the agent supplies observed model/UI pairs after checking current raw evidence."""
        out=self.restore_for_ui(identity,value,session)
        if not session or not presentation or not paired:return out
        model=[];ui=[]
        for observation,projected,raw,receipt in paired:
            checked=self.checked_observation_ui(identity,session,observation,raw,receipt)
            if checked is None or checked!=projected:return out
            model.append(observation);ui.append(projected)
        from fde_product.w06.analysis_scope import current_observations
        model=current_observations(model);ui=current_observations(ui)
        if out.get('validation_passed') is False:
            claim = out.get('model_claim')
            if out.get('validation_code') != 'FINAL_TYPED_CONTRACT' or not isinstance(claim, dict):
                return out
            refs = claim.get('evidence_ids')
            expected = [o['result'].get('evidence_id') for o in model]
            if (not expected or any(not isinstance(ref, str) or not ref for ref in expected)
                    or not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs)
                    or len(refs) != len(set(refs)) or set(refs) != set(expected)):
                return out
            try:
                summary = presentation.fact_summary(ui)
                if not summary:
                    return out
                facts = {}
                from fde_product.w06.analysis_scope import latest_cohort, usable_cohort
                cohort = latest_cohort(ui)
                if cohort is not None and usable_cohort(cohort):
                    row = cohort['result']
                    for target, key in (('member_ids','member_ids'), ('unknown_member_ids','unknown_members'),
                                        ('blocked_member_ids','blocked_members'), ('registration_unknown_members','registration_unknown_members')):
                        if key in row:
                            facts[target] = deepcopy(row[key])
                    if 'unresolved_sources' in row:
                        facts['unresolved_source_ids'] = [v['source_id'] if isinstance(v, dict) else v
                                                          for v in row['unresolved_sources']]
                return {**out, **facts, 'evidence_ids':list(dict.fromkeys(expected)), 'summary':'模型答复未通过校验。以下为本轮已核对的工具事实。\n'+summary,
                        'verified_facts':{'source':'current_checked_tool_observations', 'model_answer_accepted':False}}
            except (KeyError, TypeError, ValueError):
                return out
        if not out.get('validation_passed'):
            return out
        ids=set(out.get('evidence_ids',[]))
        if not all(o['result'].get('evidence_id') in ids for o in model):return out
        try:
            old=presentation.fact_summary(model)
            if old is not None and old==out.get('summary'):
                out['summary']=presentation.fact_summary(ui)
            for item in out.get('recommendations',[]):
                mid=item['member_id'];refs=set(item['evidence_ids'])
                if not any(o['name']=='get_member' and o['result'].get('member_id')==mid and o['result'].get('evidence_id') in refs for o in model):continue
                old=presentation.suggestion_text(mid,model)
                if old and old==item.get('suggestion'):item['suggestion']=presentation.suggestion_text(mid,ui)
        except (KeyError,ValueError,TypeError):return self.restore_for_ui(identity,value,session)
        return out

    def before_log(self,identity,kind,record,session):
        try:
            if kind=='metric_trace':
                # Allow only measured counters and bounded status values. Unknown nested keys,
                # arbitrary exception codes, payloads and model.last_call are never diagnostics.
                view={'record_type':'metric_diagnostic','policy':self.stamp()['ref']}
                if record.get('status') in ('ok','partial','clarify','unsupported','error','unknown'):
                    view['status']=record['status']
                for key in ('seconds','elapsed_seconds','model_calls_with_usage'):
                    value=record.get(key)
                    if type(value) in (int,float) and 0<=value<1e12:view[key]=value
                for key in ('usage','model_usage'):
                    counts=record.get(key)
                    if isinstance(counts,dict):
                        view[key]={k:v for k,v in counts.items() if k in ('prompt_tokens','completion_tokens','total_tokens')
                                   and type(v) is int and 0<=v<10**12}
                return view
            if kind=='run_record' and isinstance(record,dict):
                safe=deepcopy(record)
                for obs in safe.get('observations',[]):
                    if obs.get('name') in MEMBER_TOOLS and isinstance(obs.get('result'),dict):
                        # Observations already contain model aliases. Do not mint aliases for aliases.
                        res=obs['result']
                        for key in ('orders','cards','accounts','attributes','evidence_details','review_records','members','policy'):
                            res.pop(key,None)
                if isinstance(safe.get('result'),dict):
                    safe['result']={k:v for k,v in safe['result'].items() if k in ('status','evidence_ids','validation_passed','validation_code','validation_scope')}
                return self.fields.transport(safe)
            return self.fields.transport(record)
        except Exception:
            if kind in ('metric_trace','run_record','checkpoint'):raise ModelError('W06_LOG_PROJECTION_FAILED') from None
            return {'status':'error','code':'W06_LOG_PROJECTION_FAILED'}

    def before_query(self, identity, tool, args):
        role = identity.get('role')
        rule = self.roles.get(role)
        if not rule or rule['scope'] != identity.get('scope_level'):
            return denial('TOOL_DENIED','当前身份未匹配已配置的岗位范围，请核对登录账号。')
        if tool not in rule['tools'] or not self.enforcer.enforce(role,'tool:'+tool,'call'):
            names = {'query_metrics':'获准汇总指标查询','retrieve_knowledge':'通用业务知识检索',
                     'member_cohort':'授权范围内的会员圈选','get_member':'授权范围内的会员详情',
                     'member_relations':'授权范围内的会员关联记录'}
            granted = [description for name, description in names.items()
                       if name in rule['tools'] and self.enforcer.enforce(role,'tool:'+name,'call')]
            reason = '当前岗位只可使用' + '、'.join(granted) + '。' if granted else '当前岗位未配置可用工具，请核对登录账号。'
            return denial('TOOL_DENIED', reason)
        if tool == 'member_cohort' and (args.get('store_id') or args.get('store_ids')):
            return self._member_store_guard(identity, args)
        if tool == 'query_metrics':
            return self._metric_guard(identity, args)

    @cached_property
    def _store_directory(self):
        return Directory(self.context['accounts'], self.context['project'])

    def _member_store_guard(self, identity, args):
        directory = self._store_directory
        values = ([args['store_id']] if args.get('store_id') else []) + list(args.get('store_ids') or [])
        permitted = identity['store_ids']
        allowed = directory.known_stores if permitted is None else set(permitted)
        missing, ambiguous = [], []
        for value in values:
            code, candidates = directory.match_store(value, identity)
            matches = {row['store_id'] for row in candidates} if candidates else (
                {code} if code in directory.known_stores else set())
            if not matches:
                missing.append(value)
            elif not matches.intersection(allowed):
                if identity['scope_level'] == 'region':
                    scope = identity['region'] + '大区辖内门店'
                else:
                    scope = '门店 ' + '、'.join(sorted(allowed))
                return denial('SCOPE_DENIED', f'当前账号仅可核对{scope}登记的会员和授权范围内的记录。')
            elif candidates:
                ambiguous.append((value, [row for row in candidates if row['store_id'] in allowed]))
        if missing:
            return {'status':'not_found', 'code':'STORE_NOT_FOUND', 'missing_store_ids':sorted(set(missing)),
                    'member_ids':[], 'reason':'未能匹配所请求的门店，请确认门店名称或编号。'}
        if ambiguous:
            name, options = ambiguous[0]
            codes = '、'.join(row['store_id'] for row in options)
            return {'status':'not_found', 'code':'STORE_NAME_AMBIGUOUS', 'store_name':name,
                    'store_candidates':options, 'member_ids':[],
                    'reason':f'「{name}」在当前账号范围内对应多个门店编号（{codes}）。请指定门店编号后再查。'}
        return None

    @cached_property
    def _stores_by_label(self):
        # Use the same bound store directory as account resolution. One label
        # can denote several different stores.
        labels = {'store_name': {}, 'region': {}}
        for code, region, name in store_rows(Path(self.context['project'])):
            for field, value in [('store_name', name), ('region', region)]:
                labels[field].setdefault(value, set()).add(code)
        return labels

    @staticmethod
    def _metric_denial(identity, code):
        if code == 'TOOL_DENIED':
            return denial(code, '当前岗位可查获准汇总；按会员分组或筛选仅限总部会员运营。')
        if identity.get('scope_level') == 'region':
            scope = str(identity.get('region') or '') + '大区辖内门店'
        else:
            scope = '门店 ' + '、'.join(identity.get('store_ids') or [])
        return denial(code, '当前账号的门店指标只允许查询' + scope + '。')

    def _metric_guard(self, identity, args):
        invalid = denial('INVALID_METRIC_ARGUMENTS','请使用指标目录中的维度及有效筛选值。')
        if not isinstance(args,dict):
            return invalid
        groups = args.get('group_by', [])
        filters = args.get('filters', [])
        if not isinstance(groups,list) or not all(isinstance(g,str) for g in groups) or not isinstance(filters,list):
            return invalid

        # Validate filter shape before inspecting its values. The public query
        # grammar remains capped at 50 entries even for a region with many stores.
        fields = set(groups)
        selections = []
        for f in filters:
            if not isinstance(f,dict) or set(f) != {'field','op','value'} or not isinstance(f['field'],str):
                return invalid
            op, value = f['op'], f['value']
            values = [value] if op == 'eq' else value
            if op not in ('eq','in') or not isinstance(values,list) or not 1 <= len(values) <= 50:
                return invalid
            if not all(isinstance(v,str) and v for v in values):
                return invalid
            fields.add(f['field'])
            if f['field'] in STORE_AXES:
                selections.append((f['field'],values))
        if identity['role'] != 'hq_member_ops' and any(g == 'member' or g.startswith('member__') for g in fields):
            return self._metric_denial(identity,'TOOL_DENIED')

        axes = {STORE_AXES[field] for field in fields if field in STORE_AXES}
        if not axes or identity['scope_level'] == 'company':
            return None  # Ordinary company-level rollups have no store predicate.
        allowed = set(identity.get('store_ids') or [])
        if not allowed:
            return self._metric_denial(identity,'SCOPE_DENIED')

        # Never silently intersect an explicit out-of-scope store condition.
        # For names shared across scopes, ask for authorized store codes.
        bounded = set()
        for field, values in selections:
            axis = STORE_AXES[field]
            if field == axis:
                valid = set(values) <= allowed
            else:
                labels = self._stores_by_label[field.split('__')[1]]
                valid = all(v in labels and labels[v] <= allowed for v in values)
            if not valid:
                return self._metric_denial(identity,'SCOPE_DENIED')
            bounded.add(axis)
        constraints = []
        for axis in sorted(axes - bounded):
            if identity['scope_level'] == 'region':
                region = identity.get('region')
                if not region or self._stores_by_label['region'].get(region) != allowed:
                    return self._metric_denial(identity,'SCOPE_DENIED')
                constraints.append({'field':axis+'__region','op':'eq','value':region})
            elif len(allowed) == 1:
                constraints.append({'field':axis,'op':'eq','value':next(iter(allowed))})
            elif len(allowed) <= 50:
                constraints.append({'field':axis,'op':'in','value':sorted(allowed)})
            else:
                return self._metric_denial(identity,'SCOPE_DENIED')
        if constraints:
            # MetricsAgent immediately passes this intent object to query_worker.
            # Replace the list so repeated checks cannot mutate a stored result.
            args['filters'] = filters + constraints


def create_policy(context):
    return CustomerPolicy(context)
