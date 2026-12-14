"""W06 Agent: one identity per run, sessions owned by accounts, every model request through one egress guard.

What the model sees comes from one processed view of each tool result (after_result 'model'): messages,
observations and the final-answer schema built from observations all use it, so a const summary cannot carry
what the messages no longer carry. Raw results stay in memory for the current run only, to build the user's view.
"""
import hashlib, json, re, sqlite3, uuid
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from langgraph.checkpoint.sqlite import SqliteSaver
from ..actions import ActionError
from ..models import ModelError
from ..w05.integration import MemberAgent
from ..w05.runtime import digest
from .identity import IdentityError
from .runtime import SecureMemberService
from .analysis_scope import current_observations, latest_cohort, usable_cohort
from .member_task import MemberTaskGuard

def sent_system_sha256(messages, leading=True):
    """SHA-256 over the system messages of a request as it is sent, in order; each one is preceded by its UTF-8 length
    ("<bytes>:"), so one message and two messages with the same text joined do not give the same value. None without one.
    leading=True (prompt.sent_sha256, the version): the system messages before the first other message, the instructions
    with the account note and any policy change; the same for one version and one account. leading=False
    (prompt.sent_all_system_sha256, the audit): every system message, including the per-turn evidence list the W05 agent
    adds later in the conversation, so it differs from request to request.
    With a single system message this is not sha256(content): it is its own field, not prompt.sha256."""
    h, n = hashlib.sha256(), 0
    for m in messages:
        if leading and not (isinstance(m, dict) and m.get('role') == 'system'): break
        if isinstance(m, dict) and m.get('role') == 'system':
            c = m.get('content'); b = (c if isinstance(c, str) else json.dumps(c, ensure_ascii=False, sort_keys=True)).encode()
            h.update(f'{len(b)}:'.encode() + b); n += 1
    return h.hexdigest() if n else None

from .policy import protected_runtime

class EgressGuard:
    """Wraps the model object shared by the Agent and the metric agent; before_model sees every outgoing request."""
    def __init__(self, inner):
        self.__dict__['inner'] = inner; self.__dict__['agent'] = None
    def __getattr__(self, name): return getattr(self.__dict__['inner'], name)
    def __setattr__(self, name, value):
        if name in self.__dict__: self.__dict__[name] = value
        else: setattr(self.__dict__['inner'], name, value)
    def complete(self,messages,tools):
        from .egress import ControlledModel,error_code
        try:return self._complete_checked(messages,tools)
        except BaseException as exc:
            if type(self.inner) is ControlledModel:self.inner.abort(error_code(exc))
            raise

    def _complete_checked(self, messages, tools):
        agent = self.__dict__['agent']; identity = agent.current_identity if agent else None
        if identity is None: raise RuntimeError('EGRESS_WITHOUT_IDENTITY')
        kind = 'agent' if tools or len(messages) != 2 else 'metrics'
        messages = deepcopy(messages)
        if kind == 'agent' and messages and messages[0].get('role') == 'system' and isinstance(messages[0].get('content'), str):
            # The product says who is asking and which stores the account covers; the policy still sees and may change it.
            messages[0]['content'] += '\n' + agent.member_service.directory.account_note(identity)
        policy=agent.member_service.policy_for(identity)
        if getattr(policy,'requires_account',False):
            problem=agent.member_service.verify_identity(identity)
            if problem:raise ModelError(problem['code'])
        from .egress import ControlledModel
        if getattr(policy,'local_model_only',False) and type(self.inner) is not ControlledModel:
            from .recording import RecordingModel
            if getattr(self.inner,'mode',None)=='disabled':raise ModelError('W06_LOCAL_DEMO_MODEL_DISABLED')
            if not isinstance(self.inner,RecordingModel) or type(self.inner).complete is not RecordingModel.complete:
                raise ModelError('W06_EXTERNAL_MODEL_APPROVAL_PENDING')
        messages, tools = policy.before_model(identity, deepcopy(messages), deepcopy(tools), agent.current_session, kind)
        # Last step before sending: the account note and every policy change are in. Recorded, never altered: the trace's
        # model.call gets prompt.sent_sha256 (the leading system messages; prompt.sha256 on agent.run is the fixed product
        # prompt) and prompt.sent_all_system_sha256 (every system message), and the evaluation harness reads
        # agent.sent_prompt_sha256 (the leading ones) into the version manifest.
        sent, every = sent_system_sha256(messages), sent_system_sha256(messages, leading=False)
        from opentelemetry import trace
        span = trace.get_current_span()
        if sent:
            span.set_attribute('prompt.sent_sha256', sent)
            seen = getattr(agent, 'sent_prompt_sha256', None)
            if seen is not None: seen.add(sent)
        if every: span.set_attribute('prompt.sent_all_system_sha256', every)
        if getattr(policy,'requires_account',False):
            problem=agent.runtime_problem(identity)
            if problem:raise ModelError(problem['code'])
        if getattr(agent,'request_evidence',None) is not None:
            agent.request_evidence['model_call']='may_have_run'
        if type(self.inner) is ControlledModel:
            return self.inner.complete_guarded(messages,tools,agent,identity,kind)
        return self.__dict__['inner'].complete(messages, tools)

class SessionSaver(SqliteSaver):
    """Gate the graph's own synchronous reads, including pending writes and lazy lists."""
    def __init__(self,connection,agent):
        super().__init__(connection)
        self.agent=agent

    def authorize_read(self,config):
        session=self.agent.current_session
        requested=(config or {}).get('configurable',{}).get('thread_id')
        if not session or requested!=session:raise ActionError('SESSION_IDENTITY_MISMATCH')
        problem=self.agent.runtime_problem(self.agent.current_identity)
        if problem:raise ActionError(problem['code'])
        if not self.agent.current_fingerprint:raise ActionError('SESSION_POLICY_RESTART_REQUIRED')

    def get_tuple(self,config):
        # BaseCheckpointSaver.get delegates to this method.
        self.authorize_read(config)
        try:return self.checked_tuple(super().get_tuple(config))
        except ActionError:raise
        except Exception:raise ActionError('W06_CHECKPOINT_UNAVAILABLE') from None

    @staticmethod
    def checked_tuple(row):
        """Decodable bytes are not necessarily a checkpoint the graph can read.

        Check both the graph envelope and the application history it carries.
        Partial/start checkpoints are valid; present application fields must be usable.
        """
        if row is None:return None
        checkpoint=row.checkpoint
        def versions(value):
            return isinstance(value,dict) and all(isinstance(k,str) and type(v) in (str,int,float) for k,v in value.items())
        valid=(isinstance(checkpoint,dict)
               and type(checkpoint.get('v')) is int and checkpoint['v']>0
               and all(isinstance(checkpoint.get(k),str) and checkpoint[k] for k in ('id','ts'))
               and isinstance(checkpoint.get('channel_values'),dict)
               and versions(checkpoint.get('channel_versions'))
               and isinstance(checkpoint.get('versions_seen'),dict)
               and all(isinstance(k,str) and versions(v) for k,v in checkpoint['versions_seen'].items())
               and ('pending_sends' not in checkpoint or isinstance(checkpoint['pending_sends'],list))
               and (checkpoint.get('updated_channels') is None or
                    isinstance(checkpoint['updated_channels'],list) and all(isinstance(c,str) for c in checkpoint['updated_channels'])))
        if not valid:raise ActionError('W06_CHECKPOINT_UNAVAILABLE')
        SessionSaver.checked_state(checkpoint['channel_values'])
        # Pending writes can replace a valid channel during graph replay.
        for _,channel,value in row.pending_writes or []:
            SessionSaver.checked_state({channel:value})
        return row

    @staticmethod
    def checked_state(values):
        """Validate persisted State shapes, not business facts or message authenticity.

        Keep this at storage reads and the history handoff, never around a whole
        user request: bad input must retain its own error and authorization wins.
        """
        def require(ok):
            if not ok:raise ActionError('W06_CHECKPOINT_UNAVAILABLE')
        def text(value):return isinstance(value,str)
        def windows(value):
            return isinstance(value,list) and all(isinstance(pair,list) and len(pair)==2 and all(text(x) for x in pair) for pair in value)
        require(isinstance(values,dict))
        if '__start__' in values:
            SessionSaver.checked_state(values['__start__'])
        for name in ('messages','observations','time_options','confirmed_windows'):
            if name in values:require(isinstance(values[name],list))
        for message in values.get('messages',[]):
            require(isinstance(message,dict))
            role=message.get('role')
            require(isinstance(role,str) and role in ('system','user','assistant','tool'))
            content=message.get('content')
            require(content is None or text(content) or isinstance(content,list) and all(isinstance(x,dict) for x in content))
            if role in ('system','user','tool'):require(content is not None)
            if role=='tool':require(text(message.get('tool_call_id')) and bool(message['tool_call_id']))
            calls=message.get('tool_calls')
            require(calls is None or isinstance(calls,list))
            for call in calls or []:
                require(isinstance(call,dict))
                require(text(call.get('id')) and bool(call['id']) and isinstance(call.get('function'),dict))
                require(text(call['function'].get('name')) and text(call['function'].get('arguments')))
        if 'confirmed_windows' in values:require(windows(values['confirmed_windows']))
        for option in values.get('time_options',[]):
            require(isinstance(option,dict))
            require(text(option.get('id')) and text(option.get('label')) and windows(option.get('windows')))
        for name in ('time_options_token','session'):
            if name in values:require(text(values[name]))
        for name in ('steps','repairs'):
            if name in values:require(type(values[name]) is int and values[name]>=0)
        for name in ('usage','result','identity'):
            if name in values:require(isinstance(values[name],dict))
        for name in ('prompt_tokens','completion_tokens','total_tokens'):
            if name in values.get('usage',{}):require(type(values['usage'][name]) in (int,float))
        if 'draft' in values:require(values['draft'] is None or isinstance(values['draft'],dict))
        if 'action_mode' in values:require(type(values['action_mode']) is bool)
        for observation in values.get('observations',[]):
            require(isinstance(observation,dict))
            require(text(observation.get('name')) and isinstance(observation.get('result'),dict))

    def list(self,config,**kwargs):
        rows=super().list(config,**kwargs)
        try:
            while True:
                self.authorize_read(config)
                try:row=self.checked_tuple(next(rows))
                except StopIteration:return
                except ActionError:raise
                except Exception:raise ActionError('W06_CHECKPOINT_UNAVAILABLE') from None
                yield row
        finally:rows.close()


class LoggingSerde:
    """Checkpoint writes pass before_log('checkpoint'); reads are unchanged."""
    def __init__(self, inner, agent): self.inner, self.agent = inner, agent
    def dumps_typed(self, obj):
        identity = self.agent.current_identity
        if identity is not None: obj = self.agent.member_service.policy_for(identity).before_log(identity, 'checkpoint', obj, self.agent.current_session)
        return self.inner.dumps_typed(obj)
    def loads_typed(self, data): return self.inner.loads_typed(data)
    def __getattr__(self, name): return getattr(self.inner, name)

class SecureMemberAgent(MemberTaskGuard, MemberAgent):
    service_class = SecureMemberService
    current_fingerprint = None

    @staticmethod
    def registration_unknown(observations):
        # Use only the latest selection. A later refusal cannot reuse earlier IDs.
        latest = next((o['result'] for o in reversed(observations) if o['name']=='member_cohort'), {})
        value = latest.get('registration_unknown_members')
        if 'registration_unknown_members' in latest and (not isinstance(value,list) or not all(isinstance(x,str) for x in value)
                                  or len(set(value))!=len(value)):
            raise ValueError('REGISTRATION_UNKNOWN_VIEW_INVALID')
        return value

    def build_final_contract(self, observations):
        observations = current_observations(observations)
        schema = super().build_final_contract(observations)
        values = self.registration_unknown(observations)
        schema['properties']['registration_unknown_members'] = {'type':'array','items':{'type':'string'},
            'const':values if values is not None else [],
            'description':'本轮授权工具提供的注册门店未知对象，独立于条件待核名单；不得当作本店成员或分派依据。'}
        if values is not None:schema['required'].append('registration_unknown_members')
        latest=latest_cohort(observations)
        # Match the existing W05 PARTIAL_RESULT_CANNOT_COMPLETE predicate on
        # the same current evidence. Guide both JSON and tool submissions before
        # validation; never rewrite a model claim or bypass UI evidence receipts.
        unfinished = any(o['result'].get('status') != 'ok'
                         or o['result'].get('coverage_complete') is False
                         or o['result'].get('page', {}).get('complete') is False
                         for o in observations)
        if unfinished or latest is not None and not usable_cohort(latest):
            schema['properties']['status']={'const':'incomplete'}
        return schema

    def validate_final_answer(self, result, observations):
        observations = current_observations(observations)
        if not isinstance(result,dict):return super().validate_final_answer(result,observations)
        if result.get('status')=='refused' and any(o['result'].get('status') in ('ok','partial') for o in observations):
            return False,'ALLOWED_RESULT_CANNOT_BE_ALL_REFUSED'
        values = self.registration_unknown(observations)
        if (values is not None and result.get('registration_unknown_members') != values
                or values is None and result.get('registration_unknown_members',[]) != []):
            return False,'REGISTRATION_UNKNOWN_SET_MISMATCH'
        latest=latest_cohort(observations)
        if latest is not None and not usable_cohort(latest):
            if result.get('status')!='incomplete' or any(result.get(key,[])!=[] for key in
                ('member_ids','unknown_member_ids','blocked_member_ids','unresolved_source_ids','recommendations','non_recommendations')):
                return False,'LATEST_COHORT_UNAVAILABLE'
        return super().validate_final_answer(result,observations)

    def revalidated_fact_fallback(self, failed, observations):
        """A separate program view, never acceptance of a failed model answer.

        Repair only the summary and a contradictory all-refused status. Sets,
        citations, recommendations, required fields and every existing business
        validator must still pass. UI receipt checks happen separately in present.
        The original failure and claim remain in checkpoints and in the result.
        """
        if failed.get('validation_passed') is not False or failed.get('validation_code') not in (
                'FINAL_TYPED_CONTRACT','ALLOWED_RESULT_CANNOT_BE_ALL_REFUSED'):
            return None
        claim=failed.get('model_claim')
        if not isinstance(claim,dict) or self.presentation is None:return None
        observations=current_observations(observations)
        from jsonschema import validate,ValidationError
        try:
            summary=self.presentation.fact_summary(observations)
            if not isinstance(summary,str) or not observations:return None
            candidate=deepcopy(claim);candidate['summary']=summary
            if candidate.get('status')=='refused' and any(o['result'].get('status') in ('ok','partial') for o in observations):
                candidate['status']='incomplete'
            validate(candidate,self.build_final_contract(observations))
            passed,_=self.validate_final_answer(candidate,observations)
            if not passed:return None
            candidate['status']='incomplete'
            return candidate
        except (KeyError,ValueError,TypeError,ValidationError):return None

    def model_node(self, state):
        # Narrow only the current-evidence instruction and final contract. The
        # graph's original observations/messages remain available for audit.
        return super().model_node({**state,'observations':current_observations(state['observations'])})

    def __init__(self, home, model, *args, **kwargs):
        if kwargs.get('otlp_endpoint') or kwargs.get('otlp_headers') or any(args[5:]):
            raise ModelError('W06_REMOTE_TELEMETRY_FORBIDDEN')
        guard = EgressGuard(model)
        super().__init__(home, guard, *args, **kwargs)
        self.presentation = self.member_service.presentation
        if self.presentation is not None:
            for old, new in getattr(self.presentation, 'PROMPT_REPLACEMENTS', {}).items():
                self.prompt = self.prompt.replace(old, new)
            self.prompt += getattr(self.presentation, 'PROMPT_APPEND', '')
            self.prompt_hash = hashlib.sha256(self.prompt.encode()).hexdigest()
        guard.agent = self; self.current_identity = None; self.current_session = None; self.raw_results = {}; self.sent_prompt_sha256 = set(); self.ui_receipts = {}
        self.metrics.intent_guard = self.metric_intent_guard
        self.metrics.result_guard = self.metric_result_guard
        if protected_runtime(self.member_service.policy):
            self.metrics.record_guard = self.metric_record_view
            self.metrics.record_status = self.note_metric_record
            if self.home.resolve()!=self.member_service.binding_path.parent:
                raise ValueError('W06_RUN_HOME_MISMATCH')
        self.saver.serde = LoggingSerde(self.saver.serde, self)
        with self.lock:
            self.connection.execute('create table if not exists w06_session_owner(session_id text primary key, account_id text not null, created_at text not null)'); self.connection.commit()
            self.connection.execute('create table if not exists w06_session_policy(session_id text primary key, ref text not null)')
            self.connection.execute('create table if not exists w06_session_batch(session_id text primary key, batch_id text not null)')
            self.connection.commit()

    def make_saver(self,connection):
        if protected_runtime(self.member_service.policy):
            return SessionSaver(connection,self)
        return super().make_saver(connection)

    def begin_run_trace(self,trace_id):
        if self.request_evidence is not None:
            self.request_evidence['local_trace']={'trace_id':trace_id,'status':'unconfirmed'}
            self.trace_write_failed=False

    def note_local_export(self,spans,written):
        evidence=getattr(self,'request_evidence',None)
        if evidence is None:return
        record=evidence['local_trace']
        for span in spans:
            if format(span.context.trace_id,'032x')!=record.get('trace_id'):continue
            if not written:self.trace_write_failed=True
            if self.trace_write_failed:record['status']='unconfirmed'
            elif span.name=='agent.run':record['status']='saved'

    def note_metric_record(self,trace_id,filename,status):
        if self.request_evidence is not None:
            self.request_evidence['metric_records'].setdefault(trace_id,{})[filename]=status

    def metric_record_view(self,record):
        identity = self.current_identity
        if identity is None:raise ValueError('IDENTITY_REQUIRED')
        return self.member_service.policy_for(identity).before_log(identity,'metric_trace',record,self.current_session)

    def session_fingerprint(self,identity):
        service=self.member_service
        # Only this combined digest enters the session registry. The actual rendered
        # prompt, resolved scope and the home-local pseudonym key stay out of it.
        return digest({'format':3,'identity':identity,'security':service.binding_digest,
                       'members':service.member_binding_digest,'metrics':service.metrics_binding_digest,
                       'data':service.version,'aliases':service.alias_key_digest,
                       'policy':service.policy_for(identity).stamp(),
                       'presentation':getattr(self.presentation,'VERSION',None),
                       'prompt':hashlib.sha256(self.prompt.encode()).hexdigest(),
                       'account_note':service.directory.account_note(identity)})

    def runtime_problem(self,identity):
        problem=self.member_service.verify_identity(identity)
        if problem:return problem
        if self.current_fingerprint and self.session_fingerprint(identity)!=self.current_fingerprint:
            return {'status':'error','code':'SESSION_POLICY_RESTART_REQUIRED','reason':'会话上下文已变更，请开启新会话。'}
        return None

    def read_history(self,config):
        problem=self.runtime_problem(self.current_identity)
        if problem:raise ActionError(problem['code'])
        current=super().read_history(config)
        # Also check the effective state after graph replay/reducers, before run()
        # uses it for len(), concatenation, date selection or an outgoing request.
        SessionSaver.checked_state(current.values)
        return current

    def graph_tools(self,state):
        identity=state.get('identity')
        problem=self.runtime_problem(identity)
        if problem:raise ActionError(problem['code'])
        if identity!=self.current_identity:raise ActionError('IDENTITY_MISMATCH')
        if protected_runtime(self.member_service.policy_for(identity)) and not self.current_fingerprint:
            raise ActionError('SESSION_POLICY_RESTART_REQUIRED')
        return super().graph_tools(state)

    def metric_intent_guard(self, intent):
        identity = self.current_identity
        return self.runtime_problem(identity) or self.member_service.policy_for(identity).before_query(identity,'query_metrics',intent)

    def metric_result_guard(self,result):
        identity=self.current_identity
        problem=self.member_service.verify_identity(identity)
        if problem:return problem
        guard=getattr(self.member_service.policy_for(identity),'metric_result',None)
        return guard(identity,result) if guard else result

    def accounts_public(self): return self.member_service.directory.public()

    def bind_session(self, session, identity):
        problem=self.member_service.verify_identity(identity)
        if problem:raise ActionError(problem['code'])
        policy=self.member_service.policy_for(identity)
        stamp=self.session_fingerprint(identity) if protected_runtime(policy) else None
        from .egress import ControlledModel
        batch=self.model.inner.permit['batch_id'] if type(self.model.inner) is ControlledModel else None
        # The owner and version are registered atomically. Presence-only SQL never
        # opens checkpoint blobs for an unowned or unversioned historical session.
        with self.connection:
            self.connection.execute('begin immediate')
            owner=self.connection.execute('select account_id from w06_session_owner where session_id=?',[session]).fetchone()
            version=self.connection.execute('select ref from w06_session_policy where session_id=?',[session]).fetchone()
            batch_owner=self.connection.execute('select batch_id from w06_session_batch where session_id=?',[session]).fetchone()
            if batch_owner and batch_owner!=(batch,):raise ActionError('W06_SESSION_BATCH_MISMATCH')
            if batch and owner and batch_owner!=(batch,):raise ActionError('W06_FRESH_SESSION_REQUIRED')
            if owner:
                if owner[0]!=identity['account_id']:raise ActionError('SESSION_IDENTITY_MISMATCH')
                if stamp and version!=(stamp,):raise ActionError('SESSION_POLICY_RESTART_REQUIRED')
                return stamp
            if version:raise ActionError('SESSION_OWNER_UNKNOWN')
            tables=self.connection.execute("select name from sqlite_master where type='table' and name in ('checkpoints','writes')")
            for (table,) in tables:
                if self.connection.execute(f'select 1 from {table} where thread_id=? limit 1',[session]).fetchone():
                    raise ActionError('SESSION_OWNER_UNKNOWN')
            self.connection.execute('insert into w06_session_owner values (?,?,?)',[session,identity['account_id'],datetime.now(timezone.utc).isoformat()])
            if stamp:self.connection.execute('insert into w06_session_policy values (?,?)',[session,stamp])
            if batch:self.connection.execute('insert into w06_session_batch values (?,?)',[session,batch])
        return stamp

    def run(self, text=None, session=None, action_mode=False, resume=None, time_choice=None, identity=None):
        with self.lock:
            try: who = self.member_service.identity(identity)
            except IdentityError as e: raise ActionError(e.code) from None
            session = session or str(uuid.uuid4())
            if not isinstance(session, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', session): raise ActionError('INVALID_SESSION_ID')
            from .egress import ControlledModel
            if type(self.model.inner) is ControlledModel:
                self.model.inner.validate_task(text,session,who['account_id'],action_mode,resume,time_choice)
            try:self.current_fingerprint = self.bind_session(session,who)
            except sqlite3.Error:raise ActionError('W06_CHECKPOINT_UNAVAILABLE') from None
            self.diagnostic_failures = []
            self.request_evidence=({'checkpoint':{'status':'unconfirmed','session_ref':digest(session)},
                                    'run_record':{'status':'unconfirmed'},'local_trace':{'status':'unconfirmed'},
                                    'metric_records':{},'model_call':'not_attempted'}
                                   if self.current_fingerprint else None)
            self.current_identity, self.current_session, self.raw_results, self.ui_receipts = who, session, {}, {}
            try:
                out=super().run(text, session, action_mode, resume, time_choice, identity=who)
                if self.current_fingerprint:
                    self.request_evidence['checkpoint']['status']='saved'
                    if self.request_evidence['local_trace']['status']!='saved':
                        self.diagnostic_failures.append({'file':'local_trace','code':'TRACE_WRITE_UNCONFIRMED'})
                    if self.diagnostic_failures:out['diagnostics']={'status':'degraded','failures':self.diagnostic_failures}
                    problem=self.runtime_problem(who)
                    if problem:raise ActionError(problem['code'])
                    out['context_sha256']=self.current_fingerprint
                    out['audit_event']=self.record_release(out)
                    out['evidence_status']=deepcopy(self.request_evidence)
                    problem=self.runtime_problem(who)
                    if problem:raise ActionError(problem['code'])
                if type(self.model.inner) is ControlledModel:self.model.inner.finish_task(out)
                return out
            except sqlite3.Error:
                raise ActionError('W06_CHECKPOINT_UNAVAILABLE') from None
            except ModelError as exc:
                if exc.code=='W06_LOG_PROJECTION_FAILED':raise ActionError('W06_CHECKPOINT_UNAVAILABLE') from None
                raise
            finally:
                self.current_identity,self.current_session,self.current_fingerprint = None,None,None
                self.raw_results,self.ui_receipts,self.diagnostic_failures = {},{},[]
                self.request_evidence=None

    # Mount points inside the W05 tool node and run record (w05/integration.py, agent.py).
    def member_call(self, name, args, state, call_id):
        result = self.member_service.call(name,args,state['identity'],
                                          session_context=[self.current_session,self.current_fingerprint])
        self.raw_results[call_id] = (name, args, result); return result

    def tool_view(self, name, args, result, state, call_id):
        if name == 'query_metrics':
            self.raw_results[call_id] = (name, args, result)
            if result.get('diagnostics',{}).get('status')=='degraded':
                self.diagnostic_failures.extend(result['diagnostics']['failures'])
        view=self.member_service.view(state['identity'],name,args,result,'model',state.get('session'))
        receipt=getattr(self.member_service.policy_for(state['identity']),'_observation_receipt',None)
        if receipt and isinstance(result,dict) and result.get('evidence_id')==view.get('evidence_id') and result.get('evidence_id'):
            self.ui_receipts[call_id]=receipt(state['identity'],state.get('session'),name,args,result)
        return view

    def save_run_record(self,session,safe):
        if not self.current_fingerprint:return super().save_run_record(session,safe)
        try:
            # Never expose a user-supplied session identifier in the public diagnostic filename.
            path=super().save_run_record(uuid.uuid4().hex,safe)
            self.request_evidence['run_record']={'status':'saved','ref':path.relative_to(self.home).as_posix()}
            return path
        except Exception:
            self.diagnostic_failures.append({'file':'run_record','code':'DIAGNOSTIC_UNAVAILABLE'})

    def check_response(self,account_id,result):
        # Called after HTTP serialization, immediately before the response headers.
        service=self.member_service
        if not protected_runtime(service.policy):return
        try:identity=service.identity(account_id)
        except IdentityError as exc:raise ActionError(exc.code) from None
        problem=service.verify_identity(identity)
        if problem:raise ActionError(problem['code'])
        if result.get('context_sha256')!=self.session_fingerprint(identity):
            raise ActionError('SESSION_POLICY_RESTART_REQUIRED')

    def record_release(self,out):
        # This event authorizes a local response. It does not assert browser receipt.
        event=uuid.uuid4().hex
        evidence=self.request_evidence
        evidence['required_audit']={'status':'saved','ref':event}
        trace=evidence['local_trace']
        status=out.get('status')
        if status not in ('completed','refused','incomplete','clarification'):status='other'
        try:
            with closing(sqlite3.connect(self.home/'w06-audit.sqlite')) as database, database:
                database.execute('create table if not exists events(event_id text primary key, at text, account text, session_ref text, context_sha256 text, policy text, action text, destination text, result_status text, diagnostics text, trace_ref text)')
                database.execute('create table if not exists event_evidence(event_id text primary key, evidence_json text not null)')
                database.execute('insert into event_evidence values (?,?)',(event,json.dumps(evidence,sort_keys=True)))
                database.execute('insert into events values (?,?,?,?,?,?,?,?,?,?,?)',(
                    event,datetime.now(timezone.utc).isoformat(),self.current_identity['account_id'],
                    digest(self.current_session),self.current_fingerprint,
                    self.member_service.policy_for(self.current_identity).stamp()['ref'],
                    'read_response_ready','local_ui',status,'degraded' if self.diagnostic_failures else 'available',trace.get('trace_id') if trace['status']=='saved' else None))
        except sqlite3.Error:
            evidence['required_audit']={'status':'unconfirmed','correlation_id':event}
            raise ActionError('W06_REQUIRED_AUDIT_UNAVAILABLE',evidence=deepcopy(evidence)) from None
        return event

    def log_record(self, safe):
        identity = self.current_identity; policy = self.member_service.policy_for(identity)
        return policy.before_log(identity, 'run_record', {**deepcopy(safe), **self.stamp()}, self.current_session)

    def present(self, safe):
        """The signed-in user's view: tool results from raw via after_result 'ui', pseudonyms restored."""
        identity = self.current_identity; policy = self.member_service.policy_for(identity); out = deepcopy(safe)
        problem=self.runtime_problem(identity)
        if problem:return {'status':'incomplete','result':problem,'observations':[]}
        views=[];paired=[]
        check=getattr(policy,'checked_observation_ui',None)
        for o in out.get('observations', []):
            raw=self.raw_results.get(o.get('call_id'))
            if raw and raw[0]==o['name'] and raw[1]==o.get('args'):
                source_digest=digest({k:v for k,v in raw[2].items() if k!='evidence_id'})
                receipt=self.ui_receipts.get(o.get('call_id'))
                if o['result'].get('evidence_id')==source_digest==raw[2].get('evidence_id'):
                    if check:
                        ui=check(identity,self.current_session,o,raw[2],receipt)
                    else:
                        model=policy.after_result(identity,*raw,'model',self.current_session)
                        ui=dict(o,result=policy.after_result(identity,*raw,'ui',self.current_session)) if model==o['result'] else None
                    if ui is not None:
                        views.append(ui);paired.append((o,ui,raw[2],receipt));continue
            if check:
                # An unverifiable observation can itself contain stale or substituted data.
                # Keep only its tool/call reference; a missing receipt never authorizes a row.
                views.append({'name':o['name'],'call_id':o.get('call_id'),'args':{},
                              'result':{'status':'error','code':'W06_UI_EVIDENCE_UNVERIFIED','reason':'无法核对本次观察的授权依据。'}})
            else:
                views.append(o)
        out['observations']=views
        restore=getattr(policy,'restore_observed',None)
        if restore and len(paired)==len(views):
            out['result']=restore(identity,out.get('result',{}),self.current_session,self.presentation,paired)
            fallback=self.revalidated_fact_fallback(out['result'],[p[0] for p in paired])
            if fallback is not None:
                # This separate view passed the original full contract above;
                # restoration still rechecks identity/session/current HMAC pairs.
                verified=restore(identity,{**fallback,'validation_passed':True},self.current_session,self.presentation,paired)
                out['result']={**out['result'],**fallback,'summary':verified['summary'],
                    'validation_passed':False,
                    'fallback_validation':{'passed':True,'code':'CURRENT_EVIDENCE_REVALIDATED',
                        'source':'current_checked_tool_observations','model_answer_accepted':False}}
                out['status']='incomplete'
        else:
            out['result']=policy.restore_for_ui(identity,out.get('result',{}),self.current_session)
        problem=self.runtime_problem(identity)
        if problem:return {'status':'incomplete','result':problem,'observations':[]}
        return {**out, **self.stamp()}

    def stamp(self):
        identity = self.current_identity; policy = self.member_service.policy_for(identity)
        return {'account_id': identity['account_id'], 'identity_mode': identity['mode'], 'security_policy': policy.stamp(), 'presentation_version': getattr(self.presentation, 'VERSION', 'course-default')}
