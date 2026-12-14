"""Current detail/suggestion contracts; v1 adapter and its old evidence stay intact."""
from pathlib import Path
import copy,hashlib,importlib.util,json
path=Path(__file__).with_name('agent_adapter.py')
spec=importlib.util.spec_from_file_location('qinghe_current_adapter_base',path)
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
integration=base.integration

def cohort_text(observation):
 text=base.cohort_text(observation);r=observation['result'];impact=r.get('query_impact',{})
 # A complete row scan does not resolve unknown account/store ownership.
 if impact.get('scan_scope')=='all_quarantined_rows_before_metric_filtering' and not impact.get('quarantine_scope_complete'):
  text+='\n'+f"本批已扫描{impact['inspected_quarantine_count']}条隔离订单；其中无法归属的批次缺口{r['review_totals']['unassigned_batch_gap_orders']}条。已扫描全部隔离行，归属及影响核查范围未完整，仍待补证；这两种状态分别记录。"
 return text
base.presentation.cohort_text=cohort_text

def mobile_text(attributes):
 values=attributes.get('masked_mobiles',[])
 if attributes.get('conflicts',{}).get('mobile'):
  return '脱敏手机'+base.original_presentation.attribute_text(attributes,'mobile',None)+'；属性不同不推翻已核实关联，相同也不证明同一人，来源原值保留。'
 return '脱敏手机 '+(json.dumps(values,ensure_ascii=False) if values else '未知／未提供')+'；相同不证明同一人，未提供不构成冲突。'

def current_detail_text(d,relations):
 a=d['attributes'];p=d['policy'];fmt=base.original_presentation.attribute_text
 lines=[f"会员 {d['member_id']}：身份 {a['identity_status']}，姓名 {fmt(a,'name',a['display_name'])}；等级 {fmt(a,'tier',a['tier'])}。来源账户 {','.join(a['source_ids'])}；已知注册门店 {json.dumps(a['registered_stores'],ensure_ascii=False)}，购买门店不能替代注册门店。",
  f"本轮同一查询、快照下结论 {d['cohort_disposition']}；窗口指标 {json.dumps(d.get('metric_values',{}),ensure_ascii=False)}（金额为分），最近有效购买 {d['last_effective_purchase']}，间隔 {d['dormant_days']} 天；实际筛选条件以本轮完整 query 为准。",
  f"各渠道状态 {json.dumps(p['channels'],ensure_ascii=False)}；会员排除 {p['member_excluded']}，账户排除 {json.dumps(p['account_exclusions'],ensure_ascii=False)}，运营待核 {json.dumps(p['pending_verifications'],ensure_ascii=False)}；建议资格 {d['recommendation_allowed']}。未发现限制不等于授权。"]
 lines.append(mobile_text(a))
 for e in p.get('restriction_evidence',[]):lines.append(f"限制原文 {e['source_file']} 第{e['source_row']}行／{e['source_id']}：{e['quote']}；范围 {e['scope']}；补充确认记录 {json.dumps(e.get('confirmation_records',[]),ensure_ascii=False)}。")
 if relations:
  for s in relations['accounts']:lines.append(f"来源 {s['source_id']}／{s['source_file']} 第{s['source_row']}行，注册门店 {s.get('registered_store') or '未知'}。")
  page=relations['page'];lines.append(f"关联订单本页 {page['returned']}／总数 {page['total']}，分页完整 {page['complete']}；原单与卡来源保留在本轮关联证据。")
 lines += [base.original_presentation.follow_up_text(d),'上述补证提醒不新增资格条件；实际联系、发券和改记录均未授权。']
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

def fact_summary(observations):
 unsupported=unsupported_scope_text(observations)
 if unsupported is not None:return unsupported
 view=copy.deepcopy(observations)
 for o in view:
  if o['name']=='get_member' and o['result'].get('presentation_scope')=='facts_only_no_query_recommendation':o['result']['presentation_scope']='current_member_facts_v1'
 original=base.presentation.fact_summary(view)
 relations={o['result']['member_id']:o['result'] for o in observations if o['name']=='member_relations' and 'accounts' in o['result']}
 details=[o['result'] for o in observations if o['name']=='get_member' and o['result'].get('presentation_scope')=='same_query_verified_cohort_context']
 lines=([original] if original is not None else [])+[current_detail_text(d,relations.get(d['member_id'])) for d in details]
 lines += [mobile_text(o['result']['attributes']) for o in observations if o['name']=='get_member' and o['result'].get('presentation_scope') in ('facts_only_no_query_recommendation','current_member_facts_v1') and 'attributes' in o['result']]
 return '\n'.join(lines) if lines else None

def suggestion_text(member_id,observations):
 cohorts=[o['result'] for o in observations if o['name']=='member_cohort' and 'query_impact' in o['result']]
 details=[o['result'] for o in observations if o['name']=='get_member' and o['result'].get('member_id')==member_id and o['result'].get('presentation_scope')=='same_query_verified_cohort_context']
 if not cohorts or not details:return base.original_presentation.suggestion_text(member_id,observations)
 c,d=cohorts[-1],details[-1]
 if d['snapshot_version']!=c['snapshot_version'] or d['snapshot_token']!=c['page']['snapshot_token']:raise ValueError('SUGGESTION_QUERY_SNAPSHOT_MISMATCH')
 def condition(q):
  value=base.CohortRequest.model_validate(q).model_dump(mode='json');value.pop('page',None);return value
 if condition(d['query'])!=condition(c['query']):raise ValueError('SUGGESTION_QUERY_SNAPSHOT_MISMATCH')
 row=next((x for x in c.get('members',[]) if x['member_id']==member_id),None)
 if row is None or d.get('recommendation_allowed') is not True:return None
 return (f"仅供业务复核的 {c['query']['channel']} 渠道候选 {member_id}：窗口指标 {json.dumps(row['metric_values'],ensure_ascii=False)}（金额为分），最近有效购买 {row['last_effective_purchase']}，间隔 {row['dormant_days']} 天。"
         '建议按附列适用知识证据由业务人员复核人群与执行方案，不代表已获联系授权，不执行触达。'
         +base.original_presentation.follow_up_text(d)+' 补证提醒仅按程序实际列项，不新增资格条件。')

integration.fact_summary=fact_summary
integration.suggestion_text=suggestion_text
class CurrentMemberAgent(base.CurrentMemberAgent):
 def __init__(self,*args,**kwargs):
  super().__init__(*args,**kwargs)
  self.prompt+='\n仅查询已给定会员资料与关联记录时，直接调用 get_member 和 member_relations，不额外发起无条件圈选。新版详情与建议同样使用最终 schema 提供的 const 事实，不把服务备注、未接通或回访人判断新增为客户确认待办。'
  self.prompt+='\n当圈选返回 CONDITION_NOT_SUPPORTED 时，完整保留原题的不支持条件，按最终 schema 的 const 摘要说明能力边界。用户确认不会增加系统能力；不得承诺确认后自动拆批合并去重或执行超出上限的全部条件。人工方案须说明业务另行安排且本轮未执行，维持原题则需新增实现和验证；已有明确渠道不重复询问。'
  self.prompt_hash=hashlib.sha256(self.prompt.encode()).hexdigest()
