"""Bounded task obligations for explicit member queries in the current user turn.

This is not a general natural-language task verifier. It never supplies query
arguments, broadens permissions, or executes a substitute cohort. Rejected model
calls remain in checkpoint messages; they are not business evidence. Consequently
they cannot supersede a cohort or authorize UI restoration under N03.
"""
import json
import re


def explicit_contact_channel(text):
    """Current explicit contact channel only; neither a target nor permission."""
    if not isinstance(text,str):return None
    clauses=re.split(r'[，,。；;\n]',text)
    current='，'.join(c for c in clauses if not re.match(r'\s*(?:请\s*)?(?:不|勿|别|无需|无须)',c))
    channels=[v for word,v in [('短信','sms'),('电话','telephone')] if word in current]
    return channels[0] if len(channels)==1 else None


def explicit_member_task(text):
    if not isinstance(text, str):
        return None
    # Ignore prohibitions when deciding which affirmative task was requested.
    clauses = re.split(r'[，,。；;\n]', text)
    affirmative = '，'.join(c for c in clauses if not re.match(r'\s*(?:请\s*)?(?:不|勿|别|无需|无须)', c))
    members = list(dict.fromkeys(re.findall(r'(?<![A-Za-z0-9])U[0-9a-f]{24}(?![A-Za-z0-9])', affirmative)))
    if not members or len(members) > 8:
        return None
    if not re.search(r'(?:查看|查询|核对|获取|展示)', affirmative):
        return None
    tools = []
    channel=explicit_contact_channel(text)
    if re.search(r'资料|详情|联系限制|来源账户|最近有效购买|最近消费|补证事项', affirmative) or channel:
        tools.append('get_member')
    if re.search(r'关联记录|关联关系|关联门店与订单|卡记录|实际订单|原卡来源|本店(?:支付|.*订单)', affirmative):
        tools.append('member_relations')
    if not tools:
        return None
    parameters = {}
    dates = set(re.findall(r'参考日\s*(\d{4}-\d{2}-\d{2})', affirmative))
    if len(dates) == 1:
        parameters['reference_date'] = next(iter(dates))
    if channel:parameters['channel']=channel
    days = set(re.findall(r'沉睡(?:门槛|阈值)\s*(\d+)\s*天', affirmative))
    if len(days) == 1:
        parameters['dormant_days'] = int(next(iter(days)))
    exclusive = not re.search(r'圈选|筛选|名单|建议|推荐|指标|净销售额|购买人数|支付订单数', affirmative)
    return {'member_ids': members, 'tools': tools, 'parameters': parameters, 'exclusive': exclusive}


class MemberTaskGuard:
    """Mixin under SecureMemberAgent: the existing validators still decide release."""
    current_member_task = None
    current_contact_channel = None

    def run(self, text=None, *args, **kwargs):
        # SecureMemberAgent already holds its run lock and has bound the identity.
        # Never infer this contract from a historical assistant or tool message.
        self.current_member_task = explicit_member_task(text)
        self.current_contact_channel = explicit_contact_channel(text)
        self.task_recoveries = 0
        self.task_rejections = []
        try:
            return super().run(text, *args, **kwargs)
        finally:
            self.current_member_task = None
            self.current_contact_channel = None
            self.task_recoveries = 0
            self.task_rejections = []

    def schemas(self, action_mode):
        schemas = super().schemas(action_mode)
        task = self.current_member_task
        if task and task['exclusive']:
            schemas = [s for s in schemas if s['function']['name'] in task['tools']]
        return schemas

    def _task_obligations(self, observations):
        task = self.current_member_task
        missing, evidence = [], []
        if not task:
            return missing, evidence
        for member in task['member_ids']:
            for tool in task['tools']:
                matches = [o for o in observations if o['name'] == tool
                           and isinstance(o.get('args'), dict) and o['args'].get('member_id') == member
                           and (tool != 'get_member' or all(o['args'].get(k) == v for k, v in task['parameters'].items()))]
                latest = matches[-1]['result'] if matches else {}
                # A genuine denial/error/not-found is an observed attempt, not a
                # successful detail result. Existing status/coverage checks keep
                # it incomplete. A result for another member never satisfies it.
                if latest.get('evidence_id') and latest.get('member_id', member) == member:
                    evidence.append(latest['evidence_id'])
                else:
                    missing.append({'tool': tool, 'member_id': member})
        return missing, evidence

    def build_final_contract(self, observations):
        schema = super().build_final_contract(observations)
        task = self.current_member_task
        if task:
            missing, _ = self._task_obligations(observations)
            if missing:
                schema['properties']['status'] = {'const': 'incomplete'}
            if task['exclusive']:
                schema['properties']['recommendations'] = {'type': 'array', 'const': []}
        return schema

    def validate_final_answer(self, result, observations):
        if self.current_member_task:
            missing, evidence = self._task_obligations(observations)
            if missing:
                return False, 'TASK_REQUIRED_TOOL_EVIDENCE_MISSING'
            citations = result.get('evidence_ids') if isinstance(result, dict) else None
            if not isinstance(citations, list) or not all(isinstance(e, str) for e in citations) or not set(evidence).issubset(citations):
                return False, 'TASK_REQUIRED_CITATION_MISSING'
        return super().validate_final_answer(result, observations)

    def _task_final(self, update, state):
        task = self.current_member_task
        if not task or not update.get('result'):
            return update
        observations = update.get('observations', state['observations'])
        missing, _ = self._task_obligations(observations)
        if missing:
            messages = list(update.get('messages', state['messages']))
            if self.task_recoveries < 2 and update.get('steps', state['steps']) < 10:
                self.task_recoveries += 1
                messages.append({'role': 'system', 'content':
                    '当前提交未完成用户指定会员任务，不能以别的查询或失败摘要替代。仍缺本轮工具证据：'
                    + json.dumps(missing, ensure_ascii=False)
                    + '。请按用户明确的参数调用；缺必要参数须澄清，不得补圈选条件，不得引用历史轮次。'})
                return {**update, 'messages': messages, 'result': {}}
            update = {**update, 'result': {
                'status': 'incomplete',
                'summary': '当前指定会员任务未完成，仍缺所需详情或关联记录的本轮证据。请核对请求参数后重新查询；没有得到完整会员结论。',
                'evidence_ids': [], 'recommendations': [],
                'validation_passed': False, 'validation_code': 'TASK_REQUIRED_TOOL_EVIDENCE_MISSING',
                'model_claim': update['result']}}
        update['result']['task_validation'] = {
            'scope': 'explicit_current_member_queries_and_citations',
            'required_tools': task['tools'], 'missing': missing,
            'required_queries_observed': not missing,
            'recovery_attempts': self.task_recoveries,
            'rejected_calls': list(self.task_rejections),
            'general_language_task_acceptance': False}
        return update

    def model_node(self, state):
        if self.current_contact_channel and not state.get('result'):
            state={**state,'messages':state['messages']+[{'role':'system','content':
                '当前用户明确询问联系渠道 '+self.current_contact_channel+'。若调用 get_member，必须显式传入该 channel；'
                'member_relations 没有 channel 参数，不添加此参数。不能把当前渠道写成未指定；'
                '没有当轮可用对象或渠道证据须澄清或待核，未写限制不等于获准联系。'}]}
        if self.current_member_task and not state.get('result'):
            missing, _ = self._task_obligations(state['observations'])
            state = {**state, 'messages': state['messages'] + [{'role': 'system', 'content':
                '当前用户明确指定会员查询。任务约束：' + json.dumps(self.current_member_task, ensure_ascii=False)
                + '；待取得本轮证据：' + json.dumps(missing, ensure_ascii=False)
                + '。get_member 查询资料，member_relations 查询关联记录。不能以圈选替代指定会员查询；'
                '只按用户明确参数调用，不擅自补默认圈选条件。最终须引用所需工具的本轮证据；失败或待核仍用 incomplete。'}]}
        update = super().model_node(state)
        # Replan a premature model submission, never a runtime/transport stop.
        # These results have no validation_passed field: preserve their original
        # failure code and do not turn an unknown/budgeted request into a retry.
        if update.get('result') and 'validation_passed' not in update['result']:
            return update
        return self._task_final(update, state)

    def tool_node(self, state):
        task = self.current_member_task
        calls = state['messages'][-1].get('tool_calls', [])
        problems = []
        if task:
            for call in calls:
                name = call.get('function', {}).get('name', '')
                if name == 'submit_member_analysis':
                    problems.append(None)
                    continue
                try:
                    args = json.loads(call['function']['arguments'])
                except (KeyError, ValueError, TypeError):
                    args = None
                code = None
                if task['exclusive'] and name not in task['tools']:
                    code = 'TASK_TOOL_MISMATCH'
                elif name in task['tools']:
                    if not isinstance(args, dict) or args.get('member_id') not in task['member_ids']:
                        code = 'TASK_MEMBER_MISMATCH'
                    elif name == 'get_member' and any(args.get(k) != v for k, v in task['parameters'].items()):
                        code = 'TASK_ARGUMENT_MISMATCH'
                problems.append(code)
        if self.current_contact_channel:
            if not problems:problems=[None]*len(calls)
            for i,call in enumerate(calls):
                if call.get('function',{}).get('name')!='get_member':continue
                try:args=json.loads(call['function']['arguments'])
                except (KeyError,ValueError,TypeError):args=None
                if not isinstance(args,dict) or args.get('channel')!=self.current_contact_channel:
                    problems[i]='TASK_CHANNEL_MISMATCH'
        if any(problems):
            messages = list(state['messages'])
            for call, code in zip(calls, problems):
                code = code or 'TASK_CALL_BATCH_REJECTED'
                name = call.get('function', {}).get('name', '')
                known = name if name in ('get_member', 'member_relations', 'member_cohort',
                                        'query_metrics', 'retrieve_knowledge', 'submit_member_analysis') else 'other'
                self.task_rejections.append({'tool': known, 'code': code})
                messages.append({'role': 'tool', 'tool_call_id': call.get('id', 'invalid'),
                                 'content': json.dumps({'status': 'error', 'code': code,
                                     'reason': '此调用与当前指定会员任务不符，本组未执行。按当前任务重新选择工具与参数。'}, ensure_ascii=False)})
            return {'messages': messages, 'observations': state['observations'], 'draft': None}
        return self._task_final(super().tool_node(state), state)
