"""W06 member service: every call carries an identity; the customer policy and customer service are bound by hash.

Without home/security-binding.json the product runs with the course account table, the W05 service and the
allow-all policy: identities and session ownership work, nothing is restricted yet. tools/w06.py bind installs
the customer files from customer/w06 (policy, service, security_policy.yaml, field overlay, Casbin files).
"""
import hashlib, hmac, inspect, json, os
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from ..w05.runtime import MemberService, digest
from .identity import Directory, IdentityError
from .policy import protected_runtime
from .policy import AllowAll, RegressionAllowAll, denial, load_policy, load_module

ENGINE = Path(__file__).resolve().parents[3]
BINDING_VERSION = 'w06-security-binding-1'

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

RETIRED = 'w06-retired.json'
snapshot_context = ContextVar('w06_snapshot_context', default=None)
BOUND_CUSTOM_PROMPT = ENGINE / 'customer/w07/prompt.md'

def require_active_home(home):
    # Even an incomplete or unreadable retirement receipt stops this home.
    if os.path.lexists(Path(home)/RETIRED):
        raise ValueError('W06_HOME_RETIRED_NEW_HOME_REQUIRED')

def retire_home(home):
    home = Path(home).resolve()
    binding=home/'security-binding.json'
    marker=home/RETIRED
    if not os.path.lexists(marker) and not binding.is_file():raise ValueError('W06_BOUND_HOME_REQUIRED')
    try:
        # Establish the block before reading or saving supporting evidence.
        with marker.open('x') as receipt:
            event={'action':'retire_home','status':'retired','at':datetime.now(timezone.utc).isoformat(),
                   'security_binding_sha256':sha(binding)}
            json.dump(event,receipt)
            receipt.flush()
            os.fsync(receipt.fileno())
        return {**event,'receipt':RETIRED,'receipt_integrity':'verified'}
    except FileExistsError:
        try:
            if marker.is_symlink() or not marker.is_file():raise ValueError()
            event=json.loads(marker.read_text())
            if (set(event)!={'action','status','at','security_binding_sha256'}
                or event['action']!='retire_home' or event['status']!='retired'
                or datetime.fromisoformat(event['at']).utcoffset() is None
                or event['security_binding_sha256']!=sha(binding)):raise ValueError()
            return {'status':'already_retired','receipt':RETIRED,'receipt_integrity':'verified'}
        except (TypeError,ValueError,OSError,KeyError):
            pass
    except OSError:
        if not os.path.lexists(marker):raise
    return {'status':'retired_evidence_pending','marker':RETIRED,'receipt_integrity':'unverified'}

def file_signature(path):
    st=path.stat()
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)

def read_security_binding(home):
    path = Path(home) / 'security-binding.json'
    if not path.exists(): return None
    b = json.loads(path.read_text())
    if b.get('version') != BINDING_VERSION: raise ValueError('W06_SECURITY_BINDING_INVALID')
    resolve = lambda rel: (path.parent / rel).resolve()
    for rel, h in b['files'].items():
        if not resolve(rel).is_file() or sha(resolve(rel)) != h: raise ValueError('W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED:' + rel)
    # The file actually selected for execution must be one of the verified
    # files. Equal content in another path is not a binding for that module.
    verified_paths = {resolve(rel) for rel in b['files']}
    customer = b.get('customer_dir')
    if any(k in b for k in ('accounts','policy_module','service_module','policy_file','fields_file')):
        if not isinstance(customer,str) or not customer.strip():
            raise ValueError('W06_SECURITY_CONFIGURATION_UNBOUND:customer_dir')
        for key, filename in {'accounts':'accounts.json','policy_module':'policy.py','service_module':'service.py','policy_file':'security_policy.yaml','fields_file':'fields.linkml.yaml'}.items():
            target = resolve(str(Path(customer) / filename))
            if target not in verified_paths or resolve(b.get(key,'')) != target:
                raise ValueError('W06_SECURITY_CONFIGURATION_UNBOUND:' + key)
        for filename in ('model.conf','policy.csv'):
            if resolve(str(Path(customer) / filename)) not in verified_paths:
                raise ValueError('W06_SECURITY_CONFIGURATION_UNBOUND:' + filename)
    if customer:
        for filename in ('privacy.py','support.py'):
            auxiliary=resolve(str(Path(customer)/filename))
            if auxiliary.exists() and auxiliary not in verified_paths:
                raise ValueError('W06_SECURITY_CONFIGURATION_UNBOUND:'+filename)
    listed_presenter = bool(customer and resolve(str(Path(customer) / 'presentation.py')) in verified_paths)
    required = b.get('presentation_required', False) or listed_presenter
    if required or 'presentation_module' in b:
        selected = b.get('presentation_module')
        if not isinstance(selected, str) or not selected.strip():
            raise ValueError('W06_PRESENTATION_MODULE_REQUIRED_REBIND_REQUIRED')
        if resolve(selected) not in verified_paths:
            raise ValueError('W06_PRESENTATION_MODULE_UNBOUND_REBIND_REQUIRED:' + selected)
    return {k: (str(resolve(v)) if isinstance(v, str) and k != 'version' else v) for k, v in b.items()}

class SecureMemberService(MemberService):
    def __init__(self, binding):
        home = Path(binding).resolve().parent
        require_active_home(home)
        bound = read_security_binding(home)
        if not bound and ((home/'w06-pseudonym.key').exists() or json.loads(Path(binding).read_text()).get('configuration',{}).get('requires_security_binding')):
            raise ValueError('W06_SECURITY_BINDING_REQUIRED')
        self.security_binding = bound
        # MemberService checks the registered module and all W05 dependency hashes
        # before it calls this factory. Customer service import may itself import W05.
        def create_bound_service(context):
            module = load_module(bound['service_module'],'w06_service_')
            return module.create_service(context)

        super().__init__(binding, service_factory=create_bound_service if bound else None)
        self.binding_digest = sha(home/'security-binding.json') if bound else None
        self.member_binding_digest = sha(self.binding_path)
        self.metrics_binding_digest = None
        self.dependency_stats = {}
        self.selected_aliases = {}
        self.invalid_code = None
        if bound:
            # Retain lexical paths to detect symlink replacements. SHA is checked on installation
            # and on file changes. Stable files only need metadata reads at release boundaries.
            raw_binding=json.loads((home/'security-binding.json').read_text())
            for key in ('accounts','policy_module','service_module','policy_file','fields_file','presentation_module'):
                if key in raw_binding:
                    selected=home/raw_binding[key]
                    if selected.is_symlink():self.selected_aliases[selected]=selected.resolve()
            files = {home/k:v for k,v in self.binding.get('module_dependencies',{}).items()}
            files.update({home/k:v for k,v in bound['files'].items()})
            files[self.binding_path] = self.member_binding_digest
            files[home/'security-binding.json'] = self.binding_digest
            metrics_path = home/'metrics-binding.json'
            metrics = json.loads(metrics_path.read_text())
            if (home/metrics['project']).resolve()!=self.project:
                raise ValueError('METRICS_MEMBER_CUSTOMER_BINDING_MISMATCH')
            self.metrics_binding_digest = files[metrics_path] = sha(metrics_path)
            for path,expected in files.items():
                self.watch_file(path,expected)
        accounts = bound['accounts'] if bound else ENGINE / 'customer/w06/accounts.json'
        self.directory = Directory(accounts, self.project)
        context = {**self.context, 'home': str(home), 'accounts': str(accounts), 'member_binding_sha256':self.member_binding_digest}
        if bound:
            context.update({k: bound[k] for k in ('policy_file', 'fields_file', 'customer_dir') if bound.get(k)})
            self.policy = load_policy(bound['policy_module'], context)
        else:
            self.policy = AllowAll(context)
        self.presentation = None
        if bound and bound.get('presentation_module'):
            self.presentation = load_module(bound['presentation_module'], 'w06_presentation_')
            if not isinstance(getattr(self.presentation, 'VERSION', None), str) or not self.presentation.VERSION:
                raise ValueError('PRESENTATION_VERSION_REQUIRED')
            if not all(callable(getattr(self.presentation, name, None)) for name in ('fact_summary', 'suggestion_text')):
                raise ValueError('PRESENTATION_CONTRACT_REQUIRED')
            replacements = getattr(self.presentation, 'PROMPT_REPLACEMENTS', {})
            if not isinstance(replacements, dict) or not all(isinstance(k, str) and isinstance(v, str) for k,v in replacements.items()):
                raise ValueError('PRESENTATION_PROMPT_CONTRACT_REQUIRED')
            if not isinstance(getattr(self.presentation, 'PROMPT_APPEND', ''), str):
                raise ValueError('PRESENTATION_PROMPT_CONTRACT_REQUIRED')
        self.regression_policy = RegressionAllowAll(context)
        self.identity_aware = 'identity' in inspect.signature(self.implementation.call).parameters

        if protected_runtime(self.policy):
            if not self.directory.version or not self.presentation or not metrics.get('contract_version'):
                raise ValueError('W06_CONTEXT_VERSION_REQUIRED')
            key_path=home/'w06-pseudonym.key'
            self.alias_key_digest = hashlib.sha256(self.policy.fields.key).hexdigest()
            self.watch_file(key_path,self.alias_key_digest)
            self.custom_prompt_bound = BOUND_CUSTOM_PROMPT.resolve() in {
                (home/k).resolve() for k in bound['files']}
            if self.custom_prompt_bound != BOUND_CUSTOM_PROMPT.exists():
                raise ValueError('W06_CUSTOM_PROMPT_REBIND_REQUIRED')

    def watch_file(self,path,expected):
        signature=file_signature(path)
        if sha(path)!=expected or file_signature(path)!=signature:
            raise ValueError('W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED')
        self.dependency_stats[path]=(signature,expected)

    def verify_files(self):
        if not self.security_binding:return None
        if not self.invalid_code:
            try:
                require_active_home(self.binding_path.parent)
                if hasattr(self,'custom_prompt_bound') and self.custom_prompt_bound!=BOUND_CUSTOM_PROMPT.exists():
                    raise ValueError('CUSTOM_PROMPT_CHANGED')
                if any(path.resolve()!=target for path,target in self.selected_aliases.items()):
                    raise ValueError('SELECTED_MODULE_CHANGED')
                for dep,(previous,expected) in self.dependency_stats.items():
                    if file_signature(dep)!=previous:
                        self.watch_file(dep,expected)
            except (ValueError,OSError) as exc:
                self.invalid_code = ('W06_HOME_RETIRED_NEW_HOME_REQUIRED' if str(exc)=='W06_HOME_RETIRED_NEW_HOME_REQUIRED'
                                     else 'W06_SECURITY_FILES_CHANGED_REBIND_REQUIRED')
        if self.invalid_code:
            return denial(self.invalid_code,'运行版本已停用或发生变化，请重新绑定并开启新会话。')
        return None

    def identity(self, account_id):
        if account_id is None and getattr(self.policy,'requires_account',False):
            raise IdentityError('IDENTITY_REQUIRED')
        return self.directory.resolve(account_id)

    def verify_identity(self, identity):
        if not isinstance(identity, dict) or not identity.get('account_id'):
            return denial('IDENTITY_REQUIRED','需要登录身份。')
        try:
            account = None if identity.get('mode') == 'regression_default' else identity['account_id']
            if self.identity(account) != identity:
                raise IdentityError('IDENTITY_MISMATCH')
        except IdentityError:
            return denial('IDENTITY_MISMATCH','登录身份与账号目录不一致。')
        return self.verify_files()

    def policy_for(self, identity):
        if getattr(self.policy,'requires_account',False): return self.policy
        return self.regression_policy if identity and identity.get('mode') == 'regression_default' else self.policy

    def invoke(self, name, args, identity):
        problem = self.verify_identity(identity)
        if problem: return problem
        policy = self.policy_for(identity)
        stamp = {'security_policy': policy.stamp()['ref'], 'security_policy_sha256': policy.sha256, 'account_id': identity['account_id']}
        result = policy.before_query(identity, name, args)
        if result is None and name == 'member_cohort':
            stores = identity.get('store_ids')
            requested = ([args['store_id']] if args.get('store_id') else []) + list(args.get('store_ids') or [])
            if getattr(policy,'requires_account',False) and stores is not None and any(
                value not in stores and not any(candidate['store_id'] in stores for candidate in (self.directory.match_store(value,identity)[1] or [])) for value in requested):
                result = denial('SCOPE_DENIED','当前账号不能查看该目标。')
            else:
                result = self.ambiguous_store(args, identity)
        if result is None:
            result = self.implementation.call(name, args, identity) if self.identity_aware else self.implementation.call(name, args)
        return {**result, 'versions': {**result.get('versions', {}), **stamp}} if isinstance(result, dict) else result

    def store_args(self, name, args, identity):
        """member_cohort only: a store name the model filled into store_id / store_ids becomes the store code before the
        contract check, the policy and the customer service see it. Same-name stores are left as typed for invoke()."""
        if name != 'member_cohort' or not isinstance(args, dict): return args, {}
        args, resolved = dict(args), {}
        def one(v):
            code, _ = self.directory.match_store(v, identity)
            if code is not None and code != v: resolved[v] = code
            return v if code is None else code
        if 'store_id' in args: args['store_id'] = one(args['store_id'])
        if isinstance(args.get('store_ids'), list): args['store_ids'] = [one(v) for v in args['store_ids']]
        return args, resolved

    def ambiguous_store(self, args, identity):
        values = ([args.get('store_id')] if args.get('store_id') is not None else []) + list(args.get('store_ids') or [])
        for v in values:
            _, candidates = self.directory.match_store(v, identity)
            if candidates:
                return {'status': 'not_found', 'code': 'STORE_NAME_AMBIGUOUS', 'store_name': v, 'store_candidates': candidates, 'member_ids': [],
                        'reason': f'「{v}」对应 {len(candidates)} 个门店编号；同名门店是否同一家店，客户尚未确认。请用户指定门店编号后再查。'}
        return None

    def call(self, name, args, identity=None, *, session_context=None):
        problem = self.verify_identity(identity)
        if problem: return {**problem,'evidence_id':digest(problem)}
        args, resolved = self.store_args(name, args, identity)
        if protected_runtime(self.policy):
            context=digest([identity,self.member_binding_digest,self.binding_digest,self.metrics_binding_digest,session_context])
            scope=hmac.new(self.policy.fields.key,context.encode(),hashlib.sha256).hexdigest()
            handle=snapshot_context.set(scope)
            try:result=super().call(name,args,identity)
            finally:snapshot_context.reset(handle)
        else:result=super().call(name,args,identity)
        problem = self.verify_identity(identity)
        if problem: return {**problem,'evidence_id':digest(problem)}
        if resolved and isinstance(result, dict) and result.get('status') != 'error':
            result = {k: v for k, v in result.items() if k != 'evidence_id'}
            result['store_names_resolved'] = [{'store_name': k, 'store_id': v} for k, v in resolved.items()]
            result['evidence_id'] = digest(result)
        # Contract failures are built by the W05 wrapper without invoke(); they carry the same policy stamp.
        if isinstance(identity, dict) and 'account_id' in identity and 'security_policy' not in result.get('versions', {}):
            policy = self.policy_for(identity); result = {k: v for k, v in result.items() if k != 'evidence_id'}
            result['versions'] = {**result.get('versions', {}), 'security_policy': policy.stamp()['ref'], 'security_policy_sha256': policy.sha256, 'account_id': identity['account_id']}
            result['evidence_id'] = digest(result)
        return result

    def call_as(self, account_id, name, args):
        """Direct entry for tools/w05.py service-call and security tests: resolves the account first."""
        try: identity = self.identity(account_id)
        except IdentityError as e: return identity_error(e.code), None
        return self.call(name, args, identity), identity

    def view(self, identity, name, args, result, destination, session=None):
        problem=self.verify_identity(identity)
        if problem:return problem
        view=self.policy_for(identity).after_result(identity, name, args, result, destination, session)
        return self.verify_identity(identity) or view

def identity_error(code):
    return {'status': 'error', 'code': code, 'reason': '没有可用的登录身份。' if code == 'IDENTITY_REQUIRED' else '账号不在客户账号表中。'}
