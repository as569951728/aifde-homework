from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import json,hashlib,shutil
R=Path(__file__).resolve().parents[2];H=Path(__file__).resolve().parent;P=R.parents[1]
read=lambda p:json.loads(p.read_text());sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n')
at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat();run=read(H/'regression01/results.json');native=read(H/'native-validation.json');repeat=read(H/'repeat-evaluation.json');group=read(R/'acceptance/identity-handoff/identity-group.json')
assert run['success'] and native['success'] and read(H/'console-api.json')['success']
assert repeat['executed']+repeat['unexecuted']==6
old=read(R/'artifacts/w05/mvp_v1_report.json');dump(R/'evidence/history/mvp_v1_report-v3.json',old)
limits=['公开检查工具不检查全部业务判断；通过不代表老师评分或业务签署','本次真实模型为固定题小样本，不能证明任意自然语言稳定性','复用本机锁定依赖，未做全新系统安装','此前人工工时未测，当前仍无运营提效基线','缺失账户补入、迁移记录更正、其他备注采用及跨类型关闭仍未实现']
current={'id':'W05-teacher-revision-v4-20261202','at':at,'runtime':str(R),'prepared':'work/prepared-v4','home':'work/home-v4','tests_run':run['tests_run'],'console_tests':30,'native_checks':len(native['checks']),'repeat_evaluation':{k:repeat[k] for k in ['planned','executed','passed','network_failures','validation_rejections','unexecuted','pass_rate_executed','success']},'formal_acceptance':False,'new_business_evidence':0,'adopted_cases':0,'closed_cases':0,'tracking_items':2351,'identity_group_accounts':12001,'existing_acceptance':read(H/'existing-acceptance-check.json'),'console_activation':read(H/'console-activation.json'),'efficiency_baseline_started':False,'summary':'V4修复验收门槛与姓名缺失边界，补身份待核分组、当前说明、采用范围及学习练习；原批次业务结果不变。','next':'V4验收台已启动8782；长期演示从本机终端start-local.command启动；本人完成3条追溯练习；按分组与明细集中给小林、老周核验。正式岗位/渠道、基线复核人/开始时间及验收授权仍待落实。','remaining_implementation_gaps':limits[-1:],'test_limits':limits,'remote_code_updated_this_revision':False}
dump(H/'current-status.json',current)
references=['setup/20261202-teacher-revision/'+n for n in ['plan-before-implementation.json','gate-red.log','gate-green.log','name-red.log','name-green.log','handoff-red-import.log','handoff-green.log','regression01/results.json','native-validation.json','name-batch-equivalence.json','console-api.json','console-tests.log','frontend-build-final.log','existing-acceptance-check.json','console-activation.json','repeat-plan.json','repeat-evaluation.json','current-status.json']]
references+=['acceptance/identity-handoff/identity-group.json','acceptance/identity-handoff/identity-accounts.csv','acceptance/learning-exercises.md','docs/w05/D-change-decision.md','docs/w05/adoption-scope.md','evidence/course-ae/case-validation.json','evidence/course-ae/D-expectation-before-run.json','evidence/course-ae/D/validation.json','evidence/history/mvp_v1_report-v3.json']
references += [x['result'] for x in repeat['attempts']]
for n in references:assert (R/n).is_file(),n
report={'data_version':old['data_version'],'rules_version':old['rules_version'],'current_runtime':'W05/实操工程-v4','formal_acceptance':False,'baseline_evidence':old['baseline_evidence'],'current_evidence':references,
 'current_state':current,'history':'evidence/history/mvp_v1_report-v3.json（仅历史，旧current字段不作为当前状态）',
 'scope_and_evidence':{'delivered_capabilities':['有效身份关联、来源属性与冲突保留、运营/渠道限制、订单分流和指标语义已进入正式prepare/bind','四项公共会员能力及原指标查询；同批资料/关系/知识支撑建议；超范围条件明确拒绝','补证收件、预检、复核、三类指定采用契约与新批次重算；类型边界见采用矩阵','验收界面必须原题且校验为True/GROUNDED，拦截答案不可记录通过','2351项跟踪事项含1个身份分组，链接12001账户子项；真实业务缺证未关闭'],
 'business_model_file':'docs/w05/business_model.md','adoption_matrix':'docs/w05/adoption-scope.md','metric_library':'work/library 与 prepared/library 使用相同当前业务说明；38指标ID/公式/单位不变',
 'unresolved_impacts':old['scope_and_evidence']['unresolved_impacts'][:0],
 'business_authorization':'只读分析与建议；无自动联系、发券、客户记录修改授权；个人试用不等于业务签署'},
 'verification_cases':[{**x,'result':'inherited_evidence_plus_V4_direct_regression','version_note':'原A–E真实证据冻结；V4直接入口等价核对见native-validation，V4重复模型仅见repeat-evaluation。D为原隔离实验，最终取舍见D-change-decision。'} for x in old['verification_cases']],
 'pending':['precise_person_total','identity_account_evidence','refund_and_missing_account_evidence','customer_will_review','formal_acceptance_authority','operational_efficiency_baseline','independent_learning_exercises','unsupported_adoption_types','stable_native_network_launch'],
 'change_log':[{'id':'T01','change':'校验失败/校验缺失/降级model_claim不可记录通过，正确待核与拒绝可验收','evidence':'gate-green.log'},
 {'id':'T02','change':'身份待核分组覆盖12001来源、5119关联接受订单，不将运营排除冒作身份确认'},
 {'id':'T03','change':'当前报告、业务模型与模型读取库重写；旧阶段全文归档；V4重新prepare/bind'},
 {'id':'T04','change':'补D实验业务依据、作用及正式版保留null/conflicts的取舍'},
 {'id':'T05','change':'历史工时缺失不补造；此次记录工具墙钟，不折算人工'},
 {'id':'T06','change':'明确三类指定采用契约及未实现恢复范围'},
 {'id':'T07','change':'只在姓名字段增加NA/N/A缺失标记，原文不变，本批结果等价'},
 {'id':'T08','change':'冻结版本与原题进行重复测试，逐次保留失败及未执行统计','result':current['repeat_evaluation']},
 {'id':'T09','change':'准备3题本人追溯练习，尚未登记本人完成'}],
 'time_log':old['time_log']+[{'stage':'teacher-revision-v4','start':read(H/'plan-before-implementation.json')['started_at'],'recorded_at':at,'kind':'AI辅助、工具执行及等待的墙钟区间','human_minutes':None,'note':'此时为报告生成时点，最终联动检查另记完成时点；不补造以前人工投入，不计作运营提效'}]}
report['scope_and_evidence']['unresolved_impacts']=[{'id':x,'status':'pending','handling':'按当前采用范围与问题单逐项核验，不推定已解决'} for x in report['pending']]
dump(R/'artifacts/w05/mvp_v1_report.json',report)
cat=read(R/'tests/w05/catalog.json');dump(R/'evidence/history/test-catalog-v3.json',cat)
old_cases={x['id']:x for x in cat['executable_cases']};old_groups={x['file']:x for x in cat['groups']}
cat.update(version='w05-v4-20261202',at=at,last_executed_run='setup/20261202-teacher-revision/regression01/results.json',executed_count=run['tests_run'],passed=run['tests_run'],failed=0,errors=0,skipped=0,known_failures=[],limits=limits,current_gap_fixes=current)
cat['groups']=[]
for file,digest in run['test_files'].items():
 rows=[x for x in run['cases'] if x['file']==file];g=dict(old_groups.get(file,{'name':file,'scope':'独立合成预期；当前证据见本轮回归'}));g.update(file=file,count=len(rows),passed=sum(x['result']=='passed' for x in rows),failed=0,sha256=digest);cat['groups'].append(g)
cat['executable_cases']=[{**old_cases.get(x['id'],{}),**x,'last_run':cat['last_executed_run'],'source_sha256':run['test_files'][x['file']],'business_acceptance':False} for x in run['cases']];dump(R/'tests/w05/catalog.json',cat)
for folder in ['docs/w05','tests/w05']:
 p=R/folder/'README.md';a=R/'evidence/history'/('README-'+folder.replace('/','-')+'-v3.md');shutil.copy2(p,a)
 p.write_text('# W05 V4 当前说明\n\n当前业务定义：docs/w05/business_model.md；唯一当前报告：artifacts/w05/mvp_v1_report.json。\n\n504项后端、30项验收台测试通过；119项原生检查通过。新增姓名缺失与身份交接测试先红后绿；历史失败留在原目录。测试数不是业务覆盖率。\n\n统一后端测试：`.venv/bin/python tools/w05_tests.py --output work/test-runs/新目录`。用例索引 tests/w05/catalog.json 与实际执行证据对应。界面测试在同级 acceptance-console 运行 unittest；模型重复结果见 setup/20261202-teacher-revision/repeat-evaluation.json。\n\n新运行使用 work/prepared-v4 与 work/home-v4；禁止改准备依赖后冒用旧绑定。补证边界、D组取舍与学习练习分别见 docs/w05/adoption-scope.md、docs/w05/D-change-decision.md、acceptance/learning-exercises.md。未取得真实新凭据或正式业务签署。\n')
(R/'AGENTS.md').write_text('# W05 V4 当前入口\n\n先读 artifacts/w05/mvp_v1_report.json 与 setup/20261202-teacher-revision/current-status.json。V3工程与V3.1包冻结；V4正式prepare为work/prepared-v4，绑定work/home-v4。\n\n先写独立预期再实现；修改同步测试、生成物、当前说明与交付包；不得改准备依赖后继续冒用绑定。指定DeepSeek。原数据与旧证据不改，业务缺证不由测试关闭，不自动联系、发券或修改客户记录。\n')
dump(P/'W05/当前版本.json',current)
print(json.dumps({'report_updated':True,'tests':run['tests_run'],'native_checks':len(native['checks']),'model':current['repeat_evaluation']},ensure_ascii=False))
