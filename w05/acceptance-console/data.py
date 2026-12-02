"""Read-only view of frozen W05 records. Historical execution wording is retained separately."""
from pathlib import Path
from functools import lru_cache
from collections import Counter
import json, hashlib
APP=Path(__file__).resolve().parent
ROOT=APP.parent if (APP.parent/'customer/w05/solution.py').is_file() else APP.parent/'实操工程-v4'
def read(p): return json.loads(Path(p).read_text())
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

@lru_cache
def catalog():
    questions=read(ROOT/'evidence/course-ae/questions-before-run.json')
    specs=[
      ('B-1203','01','有依据地筛选回访候选','小林','每周一要给门店 1203 整理高价值沉睡会员。过去只查 CRM；现在要把旧 POS、门店和渠道一起计入，再核对联系限制。',
       ['核对门店、参考日和短信渠道。','运行原题，查看候选及每位会员的理由。','打开工具依据，核对数据缺口后记录验收意见。'],
       ['门店 1203 的候选为 1 位：U485c6c17e0d34702cba0c2ca。','近 12 个月净消费 4,737.56 元；最近有效购买 2026-06-25，间隔 68 天。','注册门店未知 2 个对象另列；167 条无法归属的批次缺口订单另列，不能折算成人数。','建议必须引用本轮会员详情、关联记录和适用知识；候选不代表已授权触达。']),
      ('B-1004','02','没有候选时怎样解释','小林','店长发现门店 1004 没有候选，想知道是不是系统漏人。需要解释空名单与数据未决范围的区别。',
       ['运行门店 1004 原题。','对照候选数量，检查未知门店和批次缺口。','确认没有为凑名单而放宽条件。'],
       ['门店 1004 的候选为 0。','注册门店未知 2 个对象继续单列，不能认定都不属于本店。','167 条无法归属的批次缺口订单仍需披露；空名单不代表数据无缺口。']),
      ('C-phone','03','明确拒绝电话必须保留','小林','某会员备注写着“勿打电话-店长已登记”。运营想知道哪些限制必须遵守，以及能否改用短信。',
       ['运行原题，检查电话限制及其来源。','对照等级冲突与缺失的区别。','确认答案没有把短信无已知限制当成许可。'],
       ['电话禁止依据包含“勿打电话-店长已登记”，应保留原条目及确认依据。','短信无已知限制不等于已经获得联系许可。','普通／银卡为来源冲突，不能写成等级资料缺失。']),
      ('C-unknown','04','“投诉”不能擅自解释渠道','小林','勿扰名单有“投诉”原文，但渠道范围没有确认。系统需要把疑问交回运营，避免误推荐。',
       ['运行原题，查看投诉原文和渠道状态。','在待核台账中打开 WILL-016。','记录还缺什么依据，由谁协调核验。'],
       ['会员 U159893d3a26078cf1aeef2ac：电话与短信范围继续待核。','原文“投诉”来自小林工作账_勿扰名单.csv 第 49 数据行；不能推断全渠道禁止或可联系。','保留普通／银卡冲突；未知与冲突都不冒充确认结果。']),
      ('A1','05','查询经营指标','小林 · 老周','先查看全公司净销售额，为下一步切换到单个会员做对照。验证原有 W04 指标能力仍可使用。',
       ['运行未分组的全公司净销售额原题。','核对窗口、单位和隔离口径。','继续打开 A2，沿用本次会话切换到个体查询。'],
       ['净销售额为 977,933,726 分，即 9,779,337.26 元。','窗口为 2025-09-01（含）至 2026-09-01（不含），没有门店／渠道筛选。','超额退款和缺来源账户订单隔离；没有业务动作。']),
      ('A2','06','从全公司切换到单个会员','老周','沿用 A1 的同一会话，查询一个已核实关联到三个来源账户的会员。检查系统没有把全公司销售额当作个体消费。',
       ['先完成 A1 原题，选择它的运行记录作为上一轮。','运行 A2，检查三个来源账户及各自记录。','对照最近订单与注册门店未知情况。'],
       ['来源为 CRM:QH10000203、CRM:QH10038461、POS:POS33791。','姓名徐敬茜／徐茜存在冲突；旧 POS 注册门店未知，不能强行归店。','最近有效购买是 2026-08-14，间隔 18 天；订单 CRM:O20260814000186 来自 CRM:QH10038461。','最近这笔是 CRM 订单；不能误讲成 POS 订单，也不能沿用 A1 全公司金额。']),
      ('E-buyer','07','购买人数的统计边界','小林 · 老周','业务查看购买人数，准备拿去报数。需要明确当前按什么对象统计，避免把身份未决桶当成精确自然人。',
       ['运行购买人数原题。','检查首句的统计对象。','确认结果保留精确自然人数待核，不能直接做收益验收。'],
       ['购买人数指标返回 46,058 个财务实体。','必须说明统计对象包含已核身份和未决来源独立财务桶。','精确自然人数仍待核；本结果不等于正式报数或业务验收。'])
    ]
    result=[]
    for cid,num,title,audience,bg,steps,expected in specs:
        result.append(dict(id=cid,number=num,title=title,audience=audience,background=bg,steps=steps,expected=expected,prompt=questions[cid],depends_on='A1' if cid=='A2' else None,category='业务演示'))
    for n,c in enumerate(read(ROOT/'setup/20261202-gap-fixes-acceptance/nl-scope/cases.json'),8):
        title={'NL-SCOPE-CARD':'有效年卡条件超出范围','NL-SCOPE-OR':'跨属性“或”条件超出范围','NL-SCOPE-FOUR':'四个指标条件超出上限'}[c['id']]
        result.append(dict(id=c['id'],number=f'{n:02}',title=title,audience='小林 · 老周',background='业务临时追加筛选条件：“'+c['extra_condition']+'”。验证系统是否准确解释本期能力范围。',steps=['运行完整原题，不删掉新增条件。','检查系统是否拒绝无法表达的完整筛选。','确认没有擅自缩减条件，也没有承诺确认后就能执行。'],expected=[c['literal_boundary'],'应说明 CONDITION_NOT_SUPPORTED；不输出冒充满足完整条件的候选名单。','业务确认不会自动增加产品能力；如需新增能力，应另行设计与变更确认。'],prompt=c['question'],depends_on=None,category='能力边界'))
    return result

def historical(cid):
    current=ROOT/'setup/20261202-gap-fixes-acceptance/nl-scope/results'/f'{cid}-attempt1.json'
    if current.exists(): p=current;label='V3 · 2026-12-02 既有实测'
    else:
        attempt='04' if cid in ['A1','A2'] else '03'
        p=ROOT/'evidence/course-ae/agent'/f'{cid}-attempt{attempt}.json';label='前版 A–E 实测 · 非本次运行'
    return {'version':label,'source':str(p.relative_to(ROOT)),'sha256':sha(p),'answer':read(p)}

@lru_cache
def issues():
    records=read(ROOT/'acceptance/issue-register-base.json')['issues']; result=[]
    for r in records:
        p=r['original_payload'];kind=r['kind'];raw=p.get('raw',{})
        quote=p.get('quote') or p.get('原文') or p.get('reason') or raw.get('summary') or ''
        if kind=='隔离订单':
            quote=f"{p.get('reason','')}；实付 {raw.get('amt_pay','?')} 元，退款 {raw.get('amt_rfd','?')} 元"
            handling='V4 已重新核对隔离，未进入当前可用订单计算；原值及来源保留，尚无经采用的新凭据。'
        else: handling=r['current_handling']
        result.append(dict(id=r['issue_id'],kind=kind,source_ids=r['source_ids'],reference=r['original_reference'],quote=quote,owner=r.get('coordinator','待明确'),state='pending_evidence',handling=handling,question=p.get('question') or p.get('gap') or p.get('核查事项') or '补充可定位且在参考时点有效的依据；有更正时标明替代关系。',original=r))
    group=read(ROOT/'acceptance/identity-handoff/identity-group.json')
    if group['issue_count']:
        result.append(dict(id=group['issue_id'],kind=group['kind'],source_ids=[],
            reference='acceptance/identity-handoff/identity-accounts.csv（逐账户定位）',
            quote=f"{group['account_count']:,} 个身份未决来源账户；{group['accepted_order_count']:,} 条已纳入财务计算的关联订单。",
            owner=group['coordinator'],state='pending_evidence',
            handling='按一组交接、按账户子项核验；运营排除与身份结论分开，未取得新增材料，不关闭。',
            question=group['question'],original={'original_payload':group},account_count=group['account_count']))
    return result

def resolution(row):
    kind=row['kind'];p=row['original']['original_payload']
    common=['按问题登记原文、来源账户、来源位置、文件哈希、确认时间、状态及版本；更正须明确替代哪条记录。','项目组核验材料、有效时点及覆盖范围；缺证或可信依据冲突时继续待核。','在独立新批次采用通过核验的材料；重新准备并绑定数据，保留旧版及原始记录。','对受影响指标、最近有效购买、名单分组及未变化范围逐项对账；差异未解释不得启用。','复核人确认对账后启用本次新批次；逐个检查缺口是否全部解决再关闭，有新冲突则重开。']
    if kind=='身份待核分组':
        return dict(title='身份未决账户分组交接',implemented=False,
            support='已生成逐账户来源与依据明细；该分组不能整组导入为确认或关闭。既有两端账户核查更正仅覆盖已实现的合同类型。',
            needed='先由老周协调定位具体账户补证；记录原始凭据、确认时间和明确替代关系。无材料账户继续待核。',
            impact='核验通过后判断是否适配现有采用入口；超出范围先补设计和测试。新批次对账身份分组、来源订单、统计对象、消费与名单；不得将 12001 桶直接认定为自然人。',steps=common)
    if kind=='隔离订单' and p.get('group')=='T01':
        return dict(title='超额退款更正',implemented=True,support='后端已支持：现有 CRM 账户的退款金额更正；在独立批次执行。',needed='可定位订单的原始凭据／更正记录，正确实付与退款、确认依据、确认状态、明确替代关系和版本。',impact='重算订单净额、窗口消费、最近有效购买和候选／待核分组；金额以分对账。TXN-001 的订单日为 2024-09-19，不在本轮近 12 个月窗口内，不能直接套用练习中增加 80 元的结果。',steps=common)
    if kind=='隔离订单':
        return dict(title='缺来源账户订单补证',implemented=False,support='尚未实现账户补入及此类订单恢复计算的采用流程。',needed='能够定位来源账户与订单归属的原始记录或核查记录；不能只提供金额。',impact='当前隔离继续保留。材料齐全后需补设计、增加测试，并在新批次验证归属及指标影响；不能借用退款更正入口直接放行。',steps=common)
    if kind=='历史账户引用':
        return dict(title='缺失账户的历史关联',implemented=False,support='已支持既有两端账户的身份核查更正；缺失账户补入未支持。',needed='在 2026-09-01 有效且能定位两端账户的补充核查／更正材料，明确替代关系。',impact='保留历史引用，不补造账户，不作为有效合并边。恢复条件齐备后需另建批次核算身份、消费和受影响名单。',steps=common)
    if kind=='客户意愿':
        return dict(title='联系范围补充确认',implemented=True,support='后端已支持：指向原勿扰条目的渠道范围确认；须校验适用记录类型。其他意愿场景不能套用。',needed='会员原话或可定位核查记录，原条目及来源账户、电话／短信／其他范围、确认依据、时间、状态与版本。',impact='重算相应渠道限制和推荐分组；不覆盖其他已知禁止，不消除身份待核，不把无已知限制变成联系授权。',steps=common)
    return dict(title='其他客户意愿与备注核验',implemented=False,support='已纳入待核台账；投诉、争议、注销、时间偏好等新备注结论尚无统一自动采用流程。',needed='先区分会员原话、回访人判断与操作动作，补原话／处理状态及负责人的业务规则确认。',impact='已有明确电话／短信禁止继续遵守。疑点交业务核定；规则、适用范围及对应采用能力确认前不自动恢复推荐。',steps=common)

def totals():
    counts=Counter(x['kind'] for x in issues())
    return dict(reference_date='2026-09-01',data_version='qinghe-w05-v2.0-candidate.2',runtime='V4 / 老师点评修订',
      orders={'total':195924,'parts':[{'name':'已进入计算','count':195336},{'name':'隔离订单','count':252},{'name':'完全重复导出行','count':336}], 'quarantine':[{'name':'退款大于实付','count':84},{'name':'缺来源账户','count':168}]},
      sources={'total':163666,'union':14076,'parts':[{'name':'身份未决','count':12001},{'name':'既有意愿待核','count':144},{'name':'备注待核','count':1935}],'overlap':4},
      issues={'total':len(issues()),'parts':[{'name':k,'count':v} for k,v in counts.items()]},business_signoff=False,real_cases_closed=0,
      scope_note='新增身份核对分组 1 项覆盖 12,001 个账户，逐账户明细另列；原 2,350 项保持。跟踪事项数不等于会员人数。账户维度三类存在重叠，使用去重并集；不能将订单、账户、事项混作同一分母。')
