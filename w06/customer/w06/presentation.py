"""PDR-01A: W05 normal presentation over W06 processed observations only.

Pure functions: no data access, no raw-results recovery and no module monkeypatch.
Ported from the frozen W05 V6.1 adapters. Restricted/new shapes remain out of scope.
"""
import copy
import json
import re
from fde_product.w05 import presentation as course
from fde_product.w05.contracts import CohortRequest
from fde_product.w06.analysis_scope import current_observations, latest_cohort, usable_cohort, unavailable_notice as course_unavailable_notice
VERSION = 'qinghe-course-exp@3'
PROMPT_REPLACEMENTS = {'圈选未做隔离核查': '隔离核查范围以本轮query_impact及其版本为准'}
PROMPT_APPEND = '\n客户正常呈现：仅查询已给定会员资料与关联记录时，调用get_member和member_relations，不额外发起无条件圈选；没有完整query/snapshot只能描述事实。固定summary与suggestion照用当前schema原值，不新增补证条件。CONDITION_NOT_SUPPORTED时保留原条件；用户确认不增加系统能力，不自动拆批合并、不删条件；人工方案由业务另行安排，本轮未执行。'
PROMPT_APPEND += '\n圈选工具若返回 registration_unknown_members，最终必须单独保留同名数组，空数组也保留；这是注册门店未知对象，不是 unknown_member_ids 条件待核对象。按固定summary逐个呈现，不得仅报数量或并入本店名单；只使用当轮已授权工具证据。'



PROMPT_APPEND += '\n大型工具结果中，$w06_table 的每行依 columns 顺序读取，再合入该表的 common 共同字段；$w06_same_as 指向同一结果内完全相同的字段。所有行均保留。逐人处置引用本轮证据，缺少依据时说明具体缺口。'


PROMPT_APPEND += ('\n每次最终提交以当前轮 submit_member_analysis 的 parameters 为准。'
                  '含 const 的字段须照交完整原值，数组逐项逐字核对，摘要保留原文和换行。'
                  '最终 status 单独读取当前提交契约；工具自身的 ok 或 unknown 属于工具状态。'
                  '逐人建议和不推荐原因仍需根据当轮证据判断。')


PROMPT_APPEND += (
    '\n历史工具输出若有 $w06_history_from，整数指向本请求 messages 从零计数的较早消息，'
    '同一路径存有完全相同的数据。历史材料可用于理解追问，本轮处置仍须引用本轮证据。'
    '需要逐人给出召回建议时，先选一位候选，按同一会员成对查 get_member 与 member_relations，'
    '并取得适用的知识依据，再按需继续。每条助手消息最多发起八次工具调用。'
    '按本轮契约逐一覆盖全部候选；证据不足者按契约记录 evidence_missing 和具体缺口。'
)


def unavailable_notice(observations):
    notice = course_unavailable_notice(observations)
    if notice:
        result = latest_cohort(observations)['result']
        if result.get('code') in {'STORE_NOT_FOUND', 'STORE_NAME_AMBIGUOUS', 'SCOPE_DENIED', 'TOOL_DENIED'} and result.get('reason'):
            return result['reason'] + '\n' + notice
    return notice


def purchase_text(row):
    latest = row.get('last_effective_purchase')
    days = row.get('dormant_days')
    if row.get('last_purchase_scope'):
        if latest is None:
            return '本次获准门店在参考日前无有效购买记录，间隔天数未知'
        return f'本次获准门店最近有效购买 {latest}，间隔 {days} 天'
    return f'最近有效购买 {latest}，间隔 {days} 天'


def legacy_cohort_text(observation):
 r=observation['result'];impact=r.get('query_impact')
 if not impact:return course.cohort_text(observation)
 if impact.get('snapshot_version')!=r.get('snapshot_version'):raise ValueError('QUARANTINE_PRESENTATION_VERSION_MISMATCH')
 request=CohortRequest.model_validate(observation['args']);totals=r['review_totals'];page=r['page']
 conditions=request.model_dump(mode='json',exclude_none=True);conditions.pop('page',None)
 scoped=impact.get('scan_scope')=='authorized_registered_member_quarantine_before_metric_filtering'
 unknown_notice=('；未知注册关系未归入本辖区，未披露全公司未知人数' if scoped else f"；注册门店未知另列{totals['registration_unknown_separate']}个")
 lines=['本轮为只读会员核对，筛选条件：'+json.dumps(conditions,ensure_ascii=False)+'。金额指标单位为分，日期窗口不含结束日。',
  f"当前核对对象{totals['reviewed_financial_objects']}个：候选{totals['candidate']}、待核{totals['pending']}、不推荐{totals['not_recommended']}{unknown_notice}。这是当前条件范围的财务对象，不是全公司精确自然人数。",
  f"候选分页：本页{page['returned']}，总候选{page['total']}；offset={page['offset']}、limit={page['limit']}、complete={page['complete']}。"]
 if scoped:
  lines.append(f"本轮只核查授权登记会员的隔离影响，已扫描{impact['inspected_quarantine_count']}条关联隔离订单；不覆盖全公司无法归属的隔离行。归属及影响核查完整状态：{impact.get('quarantine_scope_complete')}。")
  lines.append(r.get('scope_note','')+' 最近有效购买及间隔天数仅取本次获准门店的有效订单。登记范围：'+json.dumps(r.get('store_scope',{}).get('store_ids',[]),ensure_ascii=False)+'；资格使用公司口径，关联订单明细仍按账号辖区限制。')
 elif impact.get('scan_scope')=='all_quarantined_rows_before_metric_filtering' and impact.get('quarantine_scope_complete'):
  lines.append(f"本批已在指标筛选前核查隔离影响，已扫描{impact['inspected_quarantine_count']}条隔离订单；无法归属的批次缺口{totals['unassigned_batch_gap_orders']}条，单列且不折算为会员人数。")
 else:lines.append('本批隔离核查范围未完整，不能据名单或本页为空推断没有隔离影响。')
 for kind,label in [('candidate','候选'),('pending','待核'),('not_recommended','不推荐')]:
  # Candidate detail obeys pagination; other classes remain available in the review table.
  rows=r.get('members',[]) if kind=='candidate' else r['review_records'].get(kind,[])
  if len(rows) >= 20 and all(not row.get('last_purchase_scope') and list(row['metric_values']) == ['net_sales_cents'] for row in rows):
   lines.append(label+'明细（每行依次为会员代号、来源账号、窗口净消费分、最近有效购买日、间隔天数；null 表示未知）')
   for row in rows[:100]:
    cells=[row['member_id'], ','.join(row['source_ids']), row['metric_values']['net_sales_cents'],
           row['last_effective_purchase'], row['dormant_days']]
    lines.append(' | '.join('null' if item is None else str(item) for item in cells))
   if len(rows)>100:lines.append(label+'明细较多，本摘要只列前100条；完整范围以工具结构化记录为准。')
   continue
  for row in rows[:100]:
   recency = purchase_text(row) if row.get('last_purchase_scope') else f"最近有效购买{row['last_effective_purchase']}，间隔{row['dormant_days']}天"
   lines.append(f"{label} {row['member_id']}，来源{','.join(row['source_ids'])}，窗口指标{json.dumps(row['metric_values'],ensure_ascii=False)}；{recency}。")
  if len(rows)>100:lines.append(label+'明细较多，本摘要只列前100条；完整范围以工具结构化记录为准。')
 lines.append('仍有疑点按原问题继续核验；未发现限制不等于许可。未授权联系、发券或修改客户记录；本结果不代替业务验收。')
 return '\n'.join(lines)

def cohort_text(observation):
 text=legacy_cohort_text(observation);r=observation['result'];impact=r.get('query_impact',{})
 # A complete row scan does not resolve unknown account/store ownership.
 if impact.get('scan_scope')=='all_quarantined_rows_before_metric_filtering' and not impact.get('quarantine_scope_complete'):
  text+='\n'+f"本批已扫描{impact['inspected_quarantine_count']}条隔离订单；其中无法归属的批次缺口{r['review_totals']['unassigned_batch_gap_orders']}条。已扫描全部隔离行，归属及影响核查范围未完整，仍待补证；这两种状态分别记录。"
 if 'registration_unknown_members' in r:
  unknown=r['registration_unknown_members']
  text+='\n注册门店未知对象单列：'+('、'.join(unknown) if unknown else '本轮授权工具返回空列表')+'。不确认归属所查门店，不据此分派或联系；与条件待核名单分别保留。'
 return text

def registration_text(source):
 if source.get('registration_visibility')=='hidden':return '按当前权限隐藏（非来源缺失）'
 return source.get('registered_store') or '未知／来源未提供'

def relations_for_text(relations):
 # Render a private display copy; preserve raw unknown/hidden distinctions.
 if relations is None:return None
 value=copy.deepcopy(relations)
 for source in value.get('accounts',[]):
  if source.get('registration_visibility')=='hidden':source['registered_store']=registration_text(source)
  else:source.setdefault('registered_store',None)
 return value

def mobile_text(attributes):
 if attributes.get('phone_projection')=='hidden':return '手机字段按当前去向隐藏；号码不能证明同一人。'
 values=attributes.get('masked_mobiles',[])
 if attributes.get('conflicts',{}).get('mobile'):
  return '脱敏手机'+course.attribute_text(attributes,'mobile',None)+'；属性不同不推翻已核实关联，相同也不证明同一人，来源原值保留。'
 return '脱敏手机 '+(json.dumps(values,ensure_ascii=False) if values else '未知／未提供')+'；相同不证明同一人，未提供不构成冲突。'

def current_detail_text(d,relations):
 a=d['attributes'];p=d['policy'];fmt=course.attribute_text
 lines=[f"会员 {d['member_id']}：身份 {a['identity_status']}，姓名 {fmt(a,'name',a['display_name'])}；等级 {fmt(a,'tier',a['tier'])}。来源账户 {','.join(a['source_ids'])}；已知注册门店 {json.dumps(a['registered_stores'],ensure_ascii=False)}，购买门店不能替代注册门店。",
  f"本轮同一查询、快照下结论 {d['cohort_disposition']}；窗口指标 {json.dumps(d.get('metric_values',{}),ensure_ascii=False)}（金额为分），{purchase_text(d)}；实际筛选条件以本轮完整 query 为准。",
  f"各渠道状态 {json.dumps(p['channels'],ensure_ascii=False)}；会员排除 {p['member_excluded']}，账户排除 {json.dumps(p['account_exclusions'],ensure_ascii=False)}，运营待核 {json.dumps(p['pending_verifications'],ensure_ascii=False)}；建议资格 {d['recommendation_allowed']}。未发现限制不等于授权。"]
 if d.get('last_purchase_scope'):lines.append(d['last_purchase_scope'])
 lines.append(mobile_text(a))
 for e in p.get('restriction_evidence',[]):lines.append(f"限制原文 {e['source_file']} 第{e['source_row']}行／{e['source_id']}：{e['quote']}；范围 {e['scope']}；补充确认记录 {json.dumps(e.get('confirmation_records',[]),ensure_ascii=False)}。")
 if relations:
  for s in relations['accounts']:lines.append(f"来源 {s['source_id']}／{s['source_file']} 第{s['source_row']}行，注册门店 {registration_text(s)}。")
  page=relations['page'];lines.append(f"关联订单本页 {page['returned']}／总数 {page['total']}，分页完整 {page['complete']}；原单与卡来源保留在本轮关联证据。")
 lines += [course.follow_up_text(d),'上述补证提醒不新增资格条件；实际联系、发券和改记录均未授权。']
 return '\n'.join(lines)

def unsupported_scope_text(observations):
 """Describe the latest rejected selection before final answer submission.

 The program fixes capability facts in the existing final schema. This does not
 edit a model response or infer whether its arguments retained the user's text.
 A later supported selection resumes the normal summary path.
 """
 cohorts=[o for o in observations if o['name']=='member_cohort']
 if not cohorts:return None
 observation=cohorts[-1];result=observation['result']
 if result.get('status')!='unsupported' or result.get('code')!='CONDITION_NOT_SUPPORTED':return None
 args=copy.deepcopy(observation.get('args') or {});args.pop('page',None)
 return '\n'.join([
  '本轮按全部条件的圈选未完成；本次不支持的请求未返回候选名单或运营建议。',
  '工具实际收到的请求条件（金额指标单位为分，窗口不含结束日）：'+json.dumps(args,ensure_ascii=False,sort_keys=True)+'。',
  '工具报告无法一并执行的条件：'+json.dumps(result.get('unsupported_conditions',[]),ensure_ascii=False)+'。',
  '现有工具支持范围：'+str(result.get('supported_conditions','以当前工具契约为准'))+'。',
  '用户确认不会增加系统能力。当前未实现自动拆批、合并去重，也不能自动按超出工具上限的全部指标条件重新圈选。',
  '若保留全部原要求，需要先设计、实现并验证缺失能力。人工核对须由业务另行安排，本轮未执行，不视为系统已完成原题。',
  '只有用户明确修改需求后，才可按修改后的新请求重新查询；不能自行删条件、把或改成同时满足，或把人工方案称为已支持的系统能力。',
  '未授权联系、发券或修改记录。'])

def suggestion_text(member_id,observations):
 observations=current_observations(observations)
 latest_view=latest_cohort(observations)
 if latest_view is not None and not usable_cohort(latest_view):return None
 latest=next((o['result'] for o in reversed(observations) if o['name']=='member_cohort'),{})
 if latest.get('presentation_scope')=='authorized_registration_review':return None
 cohorts=[o['result'] for o in observations if o['name']=='member_cohort' and 'query_impact' in o['result']]
 details=[o['result'] for o in observations if o['name']=='get_member' and o['result'].get('member_id')==member_id and o['result'].get('presentation_scope')=='same_query_verified_cohort_context']
 if not cohorts or not details:
  suggestion = course.suggestion_text(member_id,observations)
  if suggestion and cohorts:
   row = next((r for r in cohorts[-1].get('members', []) if r['member_id'] == member_id), {})
   if row.get('last_purchase_scope'):
    suggestion += ' ' + row['last_purchase_scope']
  return suggestion
 c,d=cohorts[-1],details[-1]
 if d['snapshot_version']!=c['snapshot_version'] or d['snapshot_token']!=c['page']['snapshot_token']:raise ValueError('SUGGESTION_QUERY_SNAPSHOT_MISMATCH')
 def condition(q):
  value=CohortRequest.model_validate(q).model_dump(mode='json');value.pop('page',None);return value
 if condition(d['query'])!=condition(c['query']):raise ValueError('SUGGESTION_QUERY_SNAPSHOT_MISMATCH')
 row=next((x for x in c.get('members',[]) if x['member_id']==member_id),None)
 if row is None or d.get('recommendation_allowed') is not True:return None
 return (f"仅供业务复核的 {c['query']['channel']} 渠道候选 {member_id}：窗口指标 {json.dumps(row['metric_values'],ensure_ascii=False)}（金额为分），{purchase_text(row)}。"
         '建议按附列适用知识证据由业务人员复核人群与执行方案，不代表已获联系授权，不执行触达。'
         +course.follow_up_text(d)+' 补证提醒仅按程序实际列项，不新增资格条件。')

def normal_summary(observations):
    observations=current_observations(observations)
    unavailable=unavailable_notice(observations)
    if unavailable is not None:return unavailable
    unsupported=unsupported_scope_text(observations)
    if unsupported is not None: return unsupported
    view=copy.deepcopy(observations)
    for o in view:
        if o['name']=='get_member' and o['result'].get('presentation_scope')=='facts_only_no_query_recommendation':
            o['result']['presentation_scope']='current_member_facts_v1'
    cohorts=[o for o in view if o['name']=='member_cohort' and 'result_scope' in o['result']]
    members=[o['result'] for o in view if o['name']=='get_member' and o['result'].get('presentation_scope')=='current_member_facts_v1']
    lines=[text for o in view if o['name']=='query_metrics' if (text:=course.buyer_count_text(o['result'])) is not None]
    has_original=bool(lines or cohorts or members)
    if cohorts: lines.append(cohort_text(cohorts[-1]))
    relations={o['result']['member_id']:o['result'] for o in view if o['name']=='member_relations' and 'accounts' in o['result']}
    for m in members:
        detail=course.member_text(m,relations_for_text(relations.get(m['member_id'])),not cohorts)
        if m.get('last_purchase_scope'):detail=m['last_purchase_scope']+'\n'+detail
        if m.get('scope_note'):detail+='\n'+m['scope_note']+' 已知注册门店仅列当前授权范围。'
        if m['attributes'].get('phone_projection')=='hidden':
            detail=detail.replace('脱敏手机 []','手机字段按当前去向隐藏')
        lines.append(detail)
    knowledge=[h for o in view if o['name']=='retrieve_knowledge' for h in o['result'].get('hits',[]) if h.get('applicability')=='applicable']
    if has_original and knowledge:
        lines.append('已取得适用知识依据：'+','.join(h['node_id'] for h in knowledge)+'；来源、有效期和原片段保留在当轮检索证据。')
    details=[o['result'] for o in observations if o['name']=='get_member' and o['result'].get('presentation_scope')=='same_query_verified_cohort_context']
    lines.extend(current_detail_text(d,relations.get(d['member_id'])) for d in details)
    lines.extend(mobile_text(o['result']['attributes']) for o in observations if o['name']=='get_member' and o['result'].get('presentation_scope') in ('facts_only_no_query_recommendation','current_member_facts_v1') and 'attributes' in o['result'])
    for observation in view:
        result=observation['result']
        if observation['name']=='get_member' and 'local_consumption' in result:
            local=result['local_consumption'];label='本店' if result.get('order_scope','').startswith('本店') else '辖内门店'
            lines.append(f"{label}订单记录 {local['order_count']} 条，包含取消记录，交易状态以原单为准；这不是成交笔数，也不替代公司资格或消费口径。")
            if local['recorded_paid_cents'] is not None:
                lines.append(f"已记录支付金额 {local['recorded_paid_cents']} 分，退款金额 {local['recorded_refund_cents']} 分。")
        if observation['name']=='member_relations' and 'page' in result and result.get('order_scope','').startswith(('仅含本店订单记录','仅含辖内门店订单记录')):
            label='本店' if result['order_scope'].startswith('仅含本店') else '辖内门店'
            lines.append(f"{label}关联订单记录本页 {result['page']['returned']} 条，总数 {result['page']['total']} 条。"+result['order_scope'])
    return '\n'.join(lines) if lines else None


def local_review_items(observation, observations):
    """Describe gaps using this run's projected store facts, never hidden sources.

    These are presentation items, not new member-policy facts or workflow state.
    In particular, a model-hidden phone is not a missing source phone, and a
    later failed relation request cannot resurrect an older successful result.
    """
    d = observation['result']
    if (observation['name'] != 'get_member' or d.get('status') not in ('ok','partial')
            or d.get('presentation_scope') != 'registration_facts' or 'local_consumption' not in d):
        return []
    def reference(value):
        return isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value) is not None
    def valid_source_row(value):
        return (type(value) is int and value > 0) or (isinstance(value,str) and re.fullmatch('[0-9]+',value) is not None and any(c!='0' for c in value))
    def item(topic,known,missing,impact,next_step,refs):
        return dict(topic=topic,known=known,missing=missing,impact=impact,next_step=next_step,refs=refs)
    ref=d.get('evidence_id')
    if not reference(ref):
        return [item('current_evidence','当前详情没有可用的当轮证据引用。',
                     '未取得可校验的当前详情引用。','不能把本次展示当作有据核实结论。',
                     '重新查询权限内详情并取得有效引用；不补造来源或引用。',[])]
    rows=[];names=d.get('names',[]);phone_missing=(d.get('phone_projection')=='missing' or
        d.get('phone_projection')!='hidden' and not d.get('masked_mobiles'))
    missing=[]
    if not names:missing.append('本店登记姓名未记录')
    elif len(set(names))>1:missing.append('多个登记姓名尚未确定本次核对使用哪一个')
    if phone_missing:missing.append('本店脱敏手机未记录')
    if missing:
        rows.append(item('local_identity','当轮本店登记姓名记录为'+str(len(names))+'个；仅使用获准登记字段。',
                         '；'.join(missing)+'。','缺失或多值不能由模型裁定同一人，也不推翻既有会员关联。',
                         '请核对获准本店登记材料，补充缺失字段或明确本次使用值；保留原值与冲突，不自行合并。',[ref]))
    channel=observation.get('args',{}).get('channel')
    channel=channel if channel in ('sms','telephone') else '未指定（不默认电话）'
    rows.append(item('channel_disclosure','本次请求渠道 '+channel+'；对象在当前获准本店登记范围。',
                     '本入口未提供该对象的渠道限制原条目、原因及确认依据；这是披露能力缺口，不是断言原记录不存在。',
                     '无法据此认定无限制、全渠道禁止或允许联系；仍待核。',
                     '按《字段权限原则》及DC-13核定最小字段与去向，再请有权运营核对实际限制，并按获准范围说明依据和下一步；本次未发起核查。',[ref]))
    c=d['local_consumption'];count=c.get('order_count')
    known='本店当前返回 '+str(count)+' 条原始订单记录；支付/退款保留原口径，不当作公司净消费。'
    missing='本轮未取得可用的本店逐单关联证据。'
    impact='不能由本店汇总认定公司消费或召回资格，也不据本页认定完整覆盖。'
    next_step='若本任务需要逐单核对，请查询本店关联订单，按分页及每单来源核对；公司资格审核另行处理。'
    refs=[ref]
    candidates=[o for o in observations if o['name']=='member_relations' and o.get('args',{}).get('member_id')==d['member_id']]
    r=candidates[-1]['result'] if candidates else {}
    if (r.get('status') in ('ok','partial') and r.get('presentation_scope')=='local_relations'
            and r.get('member_id')==d['member_id'] and d.get('versions') and r.get('versions')==d['versions']
            and reference(r.get('evidence_id')) and isinstance(r.get('orders'),list) and isinstance(r.get('page'),dict)):
        refs.append(r['evidence_id']);page=r['page']
        known+=' 当轮同版本关联证据本页返回 '+str(page.get('returned'))+' 条，总记录 '+str(page.get('total'))+' 条。'
        missing='卡与来源账户关系仍待核定；本条不说明隐藏记录是否存在。'
        if any(not isinstance(o.get('provenance'),dict) or not o['provenance'].get('source_file')
               or not valid_source_row(o['provenance'].get('source_row')) for o in r['orders']):
            missing='当前关联订单有来源文件或行号缺失；不能编造逐单依据。'
        next_step='需要逐单核对时使用当轮关联证据中的原文件及行号；缺定位先补证，未覆盖页按同一上下文继续核对。卡/来源账户权限另核。'
    if count==0:
        missing+=' 本店当前记录为0，仍不能推出该会员从未消费或公司范围无消费。'
    elif c.get('recorded_paid_cents') is None or c.get('recorded_refund_cents') is None:
        missing+=' 本店原支付或退款汇总值缺失，不能按0补值。'
    rows.append(item('local_orders',known,missing,impact,next_step,refs))
    return rows


def local_review_text(observation, observations):
    rows=local_review_items(observation,observations)
    if not rows:return []
    d=observation['result']
    lines=['本次只读待核：会员 '+d['member_id']+'；权限内门店 '+ '、'.join(d['registered_stores'])+'。以下为核查建议，不代表门店已核实、已派单或已获联系许可。']
    labels={'current_evidence':'当轮依据','local_identity':'本店登记核对','channel_disclosure':'渠道信息核对','local_orders':'本店消费证据范围'}
    for row in rows:
        lines.append(labels[row['topic']]+'｜已知：'+row['known']+' 缺失：'+row['missing']+
                     ' 影响：'+row['impact']+' 下一步：'+row['next_step']+
                     ' 依据：'+('、'.join(row['refs']) or '未提供；不补造引用')+'。')
    return lines


def store_buyer_summary(result):
    """Summarize exactly the authorized grouped rows, including suppressed cells."""
    from fde_product.metrics.agent import limit_rows
    intent = result.get('intent', {})
    if (result.get('status') not in ('ok', 'partial') or intent.get('metrics') != ['buyer_count']
            or intent.get('group_by') != ['store'] or result.get('columns') != ['store', 'buyer_count']
            or not isinstance(result.get('rows'), list)):
        return None
    visible = limit_rows(result)
    rows = visible['rows']
    if any(not isinstance(row, list) or len(row) != 2 for row in rows):
        raise ValueError('STORE_BUYER_ROWS_INVALID')
    stores = {row[0] for row in rows if row[0] is not None}
    lines = [f"统计窗口 [{intent['start']},{intent['end']})，指标为各门店购买财务实体数（buyer_count）。",
             f"本次可见明细 {len(rows)} 行，其中有门店代号的不同门店 {len(stores)} 家。",
             "各行依次为门店代号和购买财务实体数：" + json.dumps(rows, ensure_ascii=False, separators=(',', ':'))]
    if visible.get('rows_truncated'):
        lines.append(f"查询共 {visible['rows_total']} 行，当前仅展示 {len(rows)} 行，不能由本页推断全体门店分布。")
    if result.get('reason'):
        lines.append(result['reason'])
    if result.get('precise_person_total_acceptance') == 'pending':
        lines.append('精确自然人数仍待核。')
    return '\n'.join(lines)


def fact_summary(observations):
    observations=current_observations(observations)
    unavailable=unavailable_notice(observations)
    if unavailable is not None:return unavailable
    lines = []
    normal = []
    for observation in observations:
        result = observation['result']
        scope = result.get('presentation_scope')
        if result.get('code') in {'POLICY_REVIEW_REQUIRED','SCOPE_DENIED','TOOL_DENIED','IDENTITY_REQUIRED','IDENTITY_MISMATCH'}:
            lines.append(result['reason'])
        elif observation['name']=='query_metrics' and (grouped := store_buyer_summary(result)) is not None:
            lines.append(grouped)
        elif observation['name']=='query_metrics' and result.get('status')=='partial' and any(
            value in ('少于5人，精确结果受限','支持人数口径待核，暂不提供精确细分值') for row in result.get('rows',[]) for value in row):
            from fde_product.metrics.agent import limit_rows
            visible=limit_rows(result)
            lines.extend(['指标窗口 ['+result['intent']['start']+','+result['intent']['end']+')，分组及指标列 '+json.dumps(result['columns'],ensure_ascii=False)+'。',
                          '各列结果 '+json.dumps(visible['rows'],ensure_ascii=False)+'，单位 '+json.dumps(result.get('units',{}),ensure_ascii=False)+'。',
                          result['reason']])
            if visible.get('rows_truncated'):lines.append(visible['truncation_note'])
        elif (observation['name']=='query_metrics' and result.get('status')=='ok'
              and course.buyer_count_text(result) is None and 'rows' in result and 'intent' in result):
            # Render authorized structured metrics even when another tool was
            # denied. Never use the model's free-text answer as fallback facts.
            from fde_product.metrics.agent import limit_rows
            visible=limit_rows(result);intent=result['intent']
            lines.extend(['已返回指标：窗口 ['+intent['start']+','+intent['end']+')，分组及指标列 '+json.dumps(result['columns'],ensure_ascii=False)+'。',
                          '各列结果 '+json.dumps(visible['rows'],ensure_ascii=False)+'，单位 '+json.dumps(result.get('units',{}),ensure_ascii=False)+'。',
                          '本次指标范围 '+json.dumps(intent.get('filters',[]),ensure_ascii=False)+'；仅适用于当前账号获准范围。'])
            if result.get('coverage_notes'):lines.append('口径与覆盖说明 '+json.dumps(result['coverage_notes'],ensure_ascii=False)+'。')
            if visible.get('rows_truncated'):lines.append(visible['truncation_note'])
        elif scope == 'authorized_registration_review':
            totals = result['review_totals']
            page = result['page']
            lines.append(f"注册范围内核查 {totals['reviewed_financial_objects']} 个对象：候选 {totals['candidate']}、不推荐 {totals['not_recommended']}、待核 {totals['pending']}。候选本页 {page['returned']}／{page['total']}。")
            lines.append('查询条件 '+json.dumps(result['query'],ensure_ascii=False,sort_keys=True)+'。无法归属的批次缺口不在本范围内，未授权实际联系。')
            for kind,label in [('candidate','候选'),('not_recommended','不推荐'),('pending','待核')]:
                rows = result['members'] if kind=='candidate' else result['review_records'][kind]
                for row in rows:
                    reasons = [('选定渠道有显式限制' if reason=='explicit_selected_channel_restriction' else reason) for reason in row['reasons']]
                    lines.append(f"{label} {row['member_id']}，窗口指标 "+json.dumps(row.get('metric_values',{}),ensure_ascii=False,sort_keys=True)+'，条件已确认 '+str(row['condition_confirmed'])+'，依据 '+('、'.join(reasons) or '按本次条件核查')+'。')
        elif scope == 'registration_facts':
            lines.append('会员 '+result['member_id']+'，权限内注册门店 '+ '、'.join(result['registered_stores'])+'。'+result['scope_note'])
            if 'local_consumption' in result:
                c = result['local_consumption']
                names=result['names']
                label='多个来源登记姓名 ' if len(set(names))>1 else '登记姓名 '
                phone='手机字段按当前去向隐藏' if result.get('phone_projection')=='hidden' else '脱敏手机 '+('、'.join(result['masked_mobiles']) or '未记录')
                lines.append(label+('、'.join(names) or '未记录')+'，'+phone+'。本店订单记录 '+str(c['order_count'])+' 条，交易状态以原记录为准。')
                if c['recorded_paid_cents'] is not None:
                    lines.append(f"已记录支付金额 {c['recorded_paid_cents']} 分，退款金额 {c['recorded_refund_cents']} 分。")
                lines.extend(local_review_text(observation, observations))
        elif scope == 'local_relations':
            lines.append('会员 '+result['member_id']+'。'+result['order_scope']+result['card_scope']+result['source_scope'])
            if 'page' in result:
                lines.append(f"本店关联订单记录本页 {result['page']['returned']} 条，总数 {result['page']['total']} 条。")
                lines.extend(f"{o['order_id']}，来源 {o['provenance']['source_file']} 第{o['provenance']['source_row']}行。" for o in result['orders'])
        else:
            normal.append(observation)
    original = normal_summary(normal)
    if original:
        lines.append(original)
    return '\n'.join(lines) if lines else None
