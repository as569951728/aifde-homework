"""Customer presentation and final-contract guidance, without changing old bindings."""
from pathlib import Path
import importlib.util,json,hashlib,sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'platform'))
from fde_product.w05 import presentation as original_presentation,integration as original_integration
from fde_product.w05.contracts import CohortRequest
def cohort_text(observation):
 r=observation['result'];impact=r.get('query_impact')
 if not impact:return original_presentation.cohort_text(observation)
 if impact.get('snapshot_version')!=r.get('snapshot_version'):raise ValueError('QUARANTINE_PRESENTATION_VERSION_MISMATCH')
 request=CohortRequest.model_validate(observation['args']);totals=r['review_totals'];page=r['page']
 conditions=request.model_dump(mode='json',exclude_none=True);conditions.pop('page',None)
 lines=['本轮为只读会员核对，筛选条件：'+json.dumps(conditions,ensure_ascii=False)+'。金额指标单位为分，日期窗口不含结束日。',
  f"当前核对对象{totals['reviewed_financial_objects']}个：候选{totals['candidate']}、待核{totals['pending']}、不推荐{totals['not_recommended']}；注册门店未知另列{totals['registration_unknown_separate']}个。这是当前条件范围的财务对象，不是全公司精确自然人数。",
  f"候选分页：本页{page['returned']}，总候选{page['total']}；offset={page['offset']}、limit={page['limit']}、complete={page['complete']}。"]
 if impact.get('scan_scope')=='all_quarantined_rows_before_metric_filtering' and impact.get('quarantine_scope_complete'):
  lines.append(f"本批已在指标筛选前核查隔离影响，已扫描{impact['inspected_quarantine_count']}条隔离订单；无法归属的批次缺口{totals['unassigned_batch_gap_orders']}条，单列且不折算为会员人数。")
 else:lines.append('本批隔离核查范围未完整，不能据名单或本页为空推断没有隔离影响。')
 for kind,label in [('candidate','候选'),('pending','待核'),('not_recommended','不推荐')]:
  # Candidate detail obeys pagination; other classes remain available in the review table.
  rows=r.get('members',[]) if kind=='candidate' else r['review_records'].get(kind,[])
  for row in rows[:100]:lines.append(f"{label} {row['member_id']}，来源{','.join(row['source_ids'])}，窗口指标{json.dumps(row['metric_values'],ensure_ascii=False)}；最近有效购买{row['last_effective_purchase']}，间隔{row['dormant_days']}天。")
  if len(rows)>100:lines.append(label+'明细较多，本摘要只列前100条；完整范围以工具结构化记录为准。')
 lines.append('仍有疑点按原问题继续核验；未发现限制不等于许可。未授权联系、发券或修改客户记录；本结果不代替业务验收。')
 return '\n'.join(lines)
def load_isolated(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
# Separate module namespaces retain the exact upstream validators. Old MemberAgent
# globals, prepared inputs, and historical binding hashes are not patched.
presentation=load_isolated('fde_product.w05.customer_current_presentation',Path(original_presentation.__file__))
presentation.cohort_text=cohort_text
integration=load_isolated('fde_product.w05.customer_current_integration',Path(original_integration.__file__))
integration.fact_summary=presentation.fact_summary
class CurrentMemberAgent(integration.MemberAgent):
 def __init__(self,*args,**kwargs):
  super().__init__(*args,**kwargs)
  self.prompt=self.prompt.replace('圈选未做隔离核查','隔离核查范围以本轮query_impact及其版本为准')
  self.prompt+='\n当前接入约定：拿到足够的本轮证据后，必须用 submit_member_analysis 提交最终结果，不用普通消息自行重写 JSON。该工具只提交分析，无业务动作。schema 中 const 为程序依据当前结果生成的准确原值，尤其 summary 和各集合必须逐字照用，不能改写。不要把未执行／失败／partial 改成 completed。仍须按用户原题决定是否要建议；需要更多证据时先调用业务工具，不能为提交而省略步骤。'
  self.prompt_hash=hashlib.sha256(self.prompt.encode()).hexdigest()
