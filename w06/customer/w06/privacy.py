"""Project scoped results. Keep structural keys separate from values carrying PII."""
from collections import defaultdict
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from fde_product.w06 import redaction
from fde_product.w06.identity import store_rows

MASK = '〔个人信息已遮盖〕'
BACKGROUND = '母婴-0到3岁'
# Source identifiers include their namespace; bare legacy account numbers are unnecessary.
SOURCE = re.compile(r'(?<![A-Za-z0-9_:])(?:CRM:QH[0-9]{8}|POS:POS[0-9]+|CRM:O[0-9]+|POS:P[0-9]+)(?![A-Za-z0-9_])')
LETTERS = str.maketrans('0123456789abcdef','abcdefghijklmnop')


def scoped_card_reference(account_id, source_file, source_row, financial_status):
    """Expose only a reference to a row in the bound course card export."""
    valid_locator = (source_file == 'crm_card_export.csv'
                     and type(source_row) is int and source_row > 0)
    reference = None
    if valid_locator:
        payload = json.dumps([account_id, source_file, source_row]).encode()
        reference = '卡来源代号-' + hashlib.sha256(payload).hexdigest()[:24].translate(LETTERS)
    if financial_status not in ('accepted_w04_card', 'quarantined_w04_card'):
        financial_status = 'unknown'
    return {
        'card_id': reference,
        'source_file': source_file if valid_locator else None,
        'source_row': source_row if valid_locator else None,
        'financial_status': financial_status,
    }


ALIAS_TEXT = r'会员代号-[a-p]{36}(?:／来源姓名-[a-p]{28})?'
ALIAS = re.compile(ALIAS_TEXT)
PERSONAL = {'name','phone','minimize'}
VALUE_KEYS = {'raw','normalized','values','value'}
TOOLS = {'query_metrics','get_member','member_relations','member_cohort','retrieve_knowledge','submit_member_analysis'}
REFERENCE = re.compile(SOURCE.pattern + r'|(?<![0-9A-Za-z])(?:[a-fA-F0-9]{64}|[UFX][a-fA-F0-9]{16,64})(?![0-9A-Za-z])|(?P<alias>'+ALIAS_TEXT+')')
ADJACENT_NUMBER = re.compile(r'(?<![0-9])(?:[0-9]{17}[0-9Xx]|1[3-9][0-9](?:[0-9]{4}|\*{4})[0-9]{4})(?![0-9])')
HEX_ID = re.compile(r'(?:[a-fA-F0-9]{64}|[UFX][a-fA-F0-9]{16,64})\Z')
PHONE = re.compile(r'1[3-9][0-9](?:[0-9]{4}|\*{4})[0-9]{4}\Z')
NUMBER = re.compile('|'.join('(?:' + r + ')' for r in redaction.PATTERNS.values()))
DOB = re.compile(r'((?:出生日期|出生年月|生日|birthday|birth)\s*[:：=为是]?\s*)[0-9]{4}[-/.年][0-9]{1,2}[-/.月][0-9]{1,2}日?',re.I)
DEVICE = re.compile(r'((?:设备(?:号|编号|指纹|ID)?|reg_dev|device(?:_id)?)\s*[:：=为是]?\s*)[a-z0-9_-]{4,}',re.I)
STORE_FIELDS = {'store_name','registered_store_name','store__store_name','home_store__store_name'}
PERSON_LABEL = re.compile(r'(?:姓名|名字|名叫)(?:是|为)?[\s：:“「]*$')
TREATMENTS = {'name','phone','minimize','free_text','internal_id','transaction','aggregate','program'}
ACTION = {'name':{'alias','authorized'}, 'phone':{'omit','masked'}, 'minimize':{'omit'}, 'free_text':{'redact'},
          'internal_id':{'reference'},'transaction':{'scoped','minimize_detail'},'aggregate':{'protected'},'program':{'classified'}}


class UniqueKeys(yaml.SafeLoader):
    """Configuration cannot silently override a previous classification or role."""
    def construct_mapping(self,node,deep=False):
        keys=[self.construct_object(k,deep=deep) for k,_ in node.value]
        if len(keys)!=len(set(keys)):raise ValueError('W06_DUPLICATE_CONFIGURATION_KEY')
        return super().construct_mapping(node,deep=deep)


def secret(home):
    if not home:
        return secrets.token_bytes(32)
    path = Path(home) / 'w06-pseudonym.key'
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            name = f.name
            f.write(secrets.token_bytes(32))
        try:
            try: os.link(name,path)
            except FileExistsError: pass
        finally: os.unlink(name)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError('W06_PSEUDONYM_KEY_INVALID')
    key=path.read_bytes()
    if len(key)!=32: raise ValueError('W06_PSEUDONYM_KEY_INVALID')
    return key


class Projection:
    def __init__(self,context,config):
        self.rules=config['field_treatment']
        for dest in ('model','ui','log'):
            if set(self.rules[dest])!=TREATMENTS or any(v not in ACTION[k] for k,v in self.rules[dest].items()):
                raise ValueError('W06_FIELD_POLICY_INVALID')
        if any(self.rules[d]['name']!='alias' or self.rules[d]['phone']!='omit' for d in ('model','log')):
            raise ValueError('W06_FIELD_POLICY_INVALID')
        if any(self.rules[d]['transaction']!='scoped' for d in ('ui','model')):
            raise ValueError('W06_UNSUPPORTED_TRANSACTION_PROJECTION')
        root=Path(context['customer_dir'])
        overlay=yaml.load(Path(context.get('fields_file',root/'fields.linkml.yaml')).read_text(),Loader=UniqueKeys)
        slots=overlay['slots']
        if sorted(slots)!=sorted(overlay['classes']['MemberToolFields']['slots']):
            raise ValueError('W06_FIELD_CONFIGURATION_INCOMPLETE')
        self.classes={}
        for k,s in slots.items():
            ann=s['annotations']
            kind=ann.get('semantic',ann['sensitivity'])
            if kind not in TREATMENTS or (ann['sensitivity']=='personal')!=(kind in ('name','phone','minimize')):
                raise ValueError('W06_FIELD_CONFIGURATION_CONFLICT')
            self.classes[k]=kind
        for k,kind in {'member_id':'internal_id','source_id':'internal_id','evidence_id':'internal_id','order_id':'internal_id',
                       'nm':'name','mobile':'phone','birth':'minimize','reg_dev':'minimize','tag':'minimize','quote':'free_text'}.items():
            if self.classes.get(k)!=kind:raise ValueError('W06_FIELD_CONFIGURATION_INCOMPLETE')
        self.key=secret(context.get('home'))
        self.names=defaultdict(set)
        self.devices=set()
        state=context.get('configuration',{}).get('state')
        if state:
            with (Path(state)/'sources.jsonl').open() as f:
                for line in f:
                    raw=json.loads(line)['raw']
                    self.add_name(raw.get('nm') or raw.get('name'))
                    if raw.get('reg_dev'): self.devices.add(raw['reg_dev'])
        self.metrics=set()
        self.catalog_labels={}
        self.dimension_labels={}
        self.store_names=set()
        self.references=REFERENCE
        if context.get('project'):
            project=Path(context['project'])
            self.catalog_labels={m['id']:m['name'] for m in json.loads((project/'catalog.json').read_text())}
            self.dimension_labels={k:v['name'] for k,v in json.loads((project/'dimensions.json').read_text())['dimensions'].items()}
            self.metrics=set(self.catalog_labels)
            # Only full labels from this bound metric project are business references.
            # Longest first preserves overlapping official store names.
            store_names=sorted({label.strip() for _,_,label in store_rows(context['project']) if label and label.strip()},key=lambda x:(-len(x),x))
            self.store_names=set(store_names)
            if store_names:
                self.references=re.compile(REFERENCE.pattern+'|(?P<store>'+ '|'.join(map(re.escape,store_names))+')')

    def add_name(self,value):
        if isinstance(value,str) and len(value.strip())>=2: self.names[len(value.strip())].add(value.strip())

    def _letters(self,parts,size):
        payload=json.dumps(parts,ensure_ascii=False,separators=(',',':')).encode()
        return hmac.new(self.key,payload,hashlib.sha256).hexdigest()[:size].translate(LETTERS)

    def code(self,identity,session,member,variant=None):
        scope=[identity['account_id'],session,member]
        stem=self._letters(['member',*scope],20)
        base='会员代号-'+stem+self._letters(['verify-member',stem],16)
        if variant is None:return base
        source=self._letters(['name',*scope,variant],12)
        return base+'／来源姓名-'+source+self._letters(['verify-name',base,source],16)

    def issued(self,alias):
        if not isinstance(alias,str) or not ALIAS.fullmatch(alias):return False
        base,_,source=alias.partition('／来源姓名-')
        stem_tag=base.removeprefix('会员代号-')
        if not hmac.compare_digest(stem_tag[20:],self._letters(['verify-member',stem_tag[:20]],16)):return False
        return not source or hmac.compare_digest(source[12:],self._letters(['verify-name',base,source[:12]],16))

    def scrub(self,text,replacement=MASK,*,allow_stores=True):
        if not isinstance(text,str) or not text or HEX_ID.fullmatch(text): return text
        # Preserve authorized references even when adjacent free text contains the same bare digits.
        parts=[];start=0
        references=self.references if allow_stores else REFERENCE
        for m in references.finditer(text):
            # Chinese prose has no token boundary between a full official label and the
            # surrounding question. Shield just the longest bound label, independently of
            # the wording. Structured store values require an exact dictionary match at
            # their callers; a person-labeled value retains its private interpretation.
            if m.lastgroup=='store' and PERSON_LABEL.search(text[:m.start()]):continue
            if m.lastgroup=='alias' and not self.issued(m[0]):continue
            parts.extend([self.scrub_part(text[start:m.start()],replacement),m[0]])
            start=m.end()
        parts.append(self.scrub_part(text[start:],replacement))
        return ''.join(parts)

    def scrub_part(self,text,replacement):
        if not text:return text
        text=DEVICE.sub(lambda m:m[1]+MASK,DOB.sub(lambda m:m[1]+MASK,text)).replace(BACKGROUND,MASK)
        text=re.sub(r'(?<![0-9a-zA-Z])[0-9a-zA-Z_-]{12,40}(?![0-9a-zA-Z])',lambda m:MASK if m[0] in self.devices else m[0],text)
        names=set()
        if re.search(r'[^\x00-\x7f]',text):
            for size,bucket in self.names.items():
                names.update(piece for i in range(max(0,len(text)-size+1)) if (piece:=text[i:i+size]) in bucket)
        # An English label can touch a phone number (the course hex-boundary rule would miss it).
        # Authorized references have already been split out, so remove such standalone digit spans.
        if ADJACENT_NUMBER.search(text):
            def number(m):
                findings=redaction.analyze(m[0])
                if not findings:raise ValueError('W06_NUMBER_REDACTION_UNCERTAIN')
                return redaction.anonymize(m[0],findings,{'DEFAULT':redaction.replace_with(lambda _:replacement)})
            text=ADJACENT_NUMBER.sub(number,text)
        if not names and not NUMBER.search(text):return text
        findings=redaction.analyze(text,names=names)
        value=redaction.anonymize(text,findings,{'DEFAULT':redaction.replace_with(lambda _:replacement)})
        if any(n in value for n in names) or NUMBER.search(value):raise ValueError('W06_REDACTION_RESIDUAL')
        return value

    @staticmethod
    def tag_quote(record,key,value):
        """Keep contact excerpts from a CRM tag, without promoting the whole tag.

        This is disclosure minimization, not a second contact-policy evaluator:
        channel decisions, pending reasons and source locators remain untouched.
        The action prefixes/boundaries follow the existing W05 contact grammar.
        Other source files carry their own contact evidence and are not tags.
        """
        if (key not in {'quote','original_quote'} or
                record.get('source_file') != 'crm_member_export.csv' or
                not isinstance(value,str)):
            return value
        entries=[]
        for part in re.split(r'[,，;；\r\n]',value):
            part=part.strip()
            if re.match(r'^(请勿再联系|勿打电话|勿发短信)(?=$|[-—:：\s])',part):
                entries.append(part)
        # P03 also grants the minimal original contact-condition fragments.
        # Do not copy surrounding family/profile/service tags. These fragments
        # explain pending evidence; they do not change the channel decision.
        condition=re.compile(r'(?:^|[,，;；/|\s])((?:联系状态[-—:：]\s*)?(?:下班后再问|周末才方便|优先留微信消息)|微信[-—:：]\s*(?:等本人回复|本人说看到了再回))(?=$|[,，;；/|。\s])')
        entries.extend(m.group(1) for m in condition.finditer(value))
        entries=list(dict.fromkeys(entries))
        return '；'.join(entries) if entries else '〔标签原文非明确联系限制片段已省略；原渠道判定保持〕'

    def project(self,identity,session,result,dest):
        rules=self.rules[dest]
        authorized=dest=='ui' and identity['role'] in self.rules['ui_personal_roles']
        reveal_name=authorized and rules['name']=='authorized'
        def names(values,member):
            for name in values:self.add_name(name)
            if reveal_name:return list(values)
            if not member:return [MASK if name else name for name in values]
            base=self.code(identity,session,member)
            multiple=len({n for n in values if n})>1
            if not multiple:return [base if n else n for n in values]
            return [self.code(identity,session,member,n) if n else n for n in values]
        def value(v,path,member,kind=None):
            if isinstance(v,(list,tuple)):
                if kind=='name' and all(x is None or isinstance(x,str) for x in v):return names(v,member)
                return [value(x,path,member,kind) for x in v]
            if isinstance(v,dict):
                member=v.get('member_id',member)
                out={}
                for k,item in v.items():
                    category=self.classes.get(k)
                    if path and path[-1]=='units' and k in self.metrics:category='aggregate'
                    if not category and (SOURCE.fullmatch(k) or HEX_ID.fullmatch(k)):category='internal_id'
                    if not category:continue
                    # Source field envelopes contain descriptive field names and actual raw/normalized values.
                    if k in {'raw','normalized','values','value'} and kind in ('name','phone','minimize'): category=kind
                    if k=='values' and 'conflicts' in path and self.classes.get(v.get('field')) in ('name','phone','minimize'):
                        category=self.classes[v['field']]
                    if k=='field':category='program'
                    if k in {'sql','aggregate_sql'} or (dest=='log' and rules['transaction']=='minimize_detail' and k in {'orders','cards','accounts','raw','evidence_details'}): continue
                    if k == 'cards' and identity['role'] != 'hq_member_ops':
                        rows = item if isinstance(item, list) else []
                        item = [scoped_card_reference(identity['account_id'], row.get('source_file'),
                                                      row.get('source_row'), row.get('financial_status'))
                                for row in rows if isinstance(row, dict)]
                    if rules[category]=='omit':
                        # Structured field schema and fixed summaries distinguish hidden vs missing by explicit notice.
                        if category=='phone' and k=='masked_mobiles':
                            out[k]=[]
                            out['phone_projection']='hidden' if item else 'missing'
                        continue
                    out[k]=value(self.tag_quote(v,k,item),path+(k,),member,category)
                return out
            if kind=='name':
                self.add_name(v)
                if not v:return v
                return v if reveal_name else self.code(identity,session,member) if member else MASK
            if kind=='phone':
                if not authorized or rules['phone']!='masked' or not isinstance(v,str) or not PHONE.fullmatch(v):return None
                return v[:3]+'****'+v[-4:]
            if isinstance(v,str):
                if path and path[-1] in {'card_no','card_id'} and v.strip() not in {'','-','NULL','无'}:
                    return '卡号代号-'+self._letters(['card',identity['account_id'],session,member,v],24)
                if kind=='internal_id' and (SOURCE.fullmatch(v) or HEX_ID.fullmatch(v)):return v
                if path and path[-1] in STORE_FIELDS:return self.scrub(v,allow_stores=v in self.store_names)
                return self.scrub(v)
            return v
        return value(result,(),None)

    def instance_kind(self,obj,field,kind):
        if field in VALUE_KEYS:
            if kind in PERSONAL:return kind
            descriptor=obj.get('field')
            if isinstance(descriptor,str) and self.classes.get(descriptor) in PERSONAL:return self.classes[descriptor]
        return self.classes.get(field)

    def private_value(self,value,kind):
        if value is None or value=='':return value
        if isinstance(value,list):return [self.private_value(x,kind) for x in value]
        if isinstance(value,dict):
            # Source-field envelopes separate descriptive metadata from actual business values.
            if not set(value)<=VALUE_KEYS|{'field','status'}:raise ValueError('W06_UNSAFE_PERSONAL_OBJECT')
            result={}
            for k,x in value.items():
                if k in VALUE_KEYS:result[k]=self.private_value(x,kind)
                elif k=='field' and isinstance(x,str) and x in self.classes:result[k]=x
                elif k=='status' and x in ('known','unknown','missing','invalid','conflict','unavailable'):result[k]=x
                else:raise ValueError('W06_UNSAFE_FIELD_METADATA')
            return result
        if kind=='name' and self.issued(value):return value
        if isinstance(value,(str,int,float,bool)):return MASK
        raise ValueError('W06_UNSAFE_PERSONAL_VALUE')

    def schema_instance(self,obj,kind=None):
        """The same field semantics protect literals in a schema and instances in a message."""
        if kind in PERSONAL:return self.private_value(obj,kind)
        if isinstance(obj,list):return [self.schema_instance(item,kind) for item in obj]
        if isinstance(obj,dict):
            out={}
            for key,item in obj.items():
                safe_key=self.scrub(key)
                if safe_key in out:raise ValueError('W06_UNSAFE_INSTANCE_KEY')
                out[safe_key]=self.schema_instance(self.tag_quote(obj,key,item),self.instance_kind(obj,key,kind))
            return out
        return self.scrub(obj)

    def schema_literal(self,schema,keyword,original,kind):
        safe=self.schema_instance(original,kind)
        if safe==original:return safe
        # A date/UUID pattern or numeric type can make redaction incompatible with the
        # original contract. Stop the request instead of silently sending an invalid schema.
        shape={k:v for k,v in schema.items() if k not in ('const','enum','default','examples')}
        checker=Draft202012Validator(shape,format_checker=FormatChecker(),registry=Registry())
        values=safe if keyword in ('examples','enum') else [safe]
        if not all(checker.is_valid(item) for item in values):
            raise ValueError('W06_UNSAFE_TYPED_INSTANCE')
        if keyword=='enum' and len({json.dumps(x,sort_keys=True) for x in values})!=len(values):
            raise ValueError('W06_UNSAFE_ENUM_COLLISION')
        return safe

    def transport(self,obj,*,key=None,schema=False,parent=None,semantic=None,tool_definition=False):
        # Only values are transformed in the JSON schema's property/required vocabulary.
        if isinstance(obj,tuple):return tuple(self.transport(x,key=key,schema=schema,parent=parent,semantic=semantic,tool_definition=tool_definition) for x in obj)
        if isinstance(obj,list):return [self.transport(x,key=key,schema=schema,parent=parent,semantic=semantic,tool_definition=tool_definition) for x in obj]
        if isinstance(obj,dict):
            out={}
            for k,v in obj.items():
                if not isinstance(k,str):out[k]=v;continue
                schema_here=schema or tool_definition and key=='function' and k=='parameters' and isinstance(v,dict)
                child_semantic=self.classes.get(k) if key=='properties' else semantic
                if schema_here and k in {'const','examples','default','enum'} and key!='properties':
                    out[k]=self.schema_literal(obj,k,v,child_semantic)
                    continue
                if not schema_here:
                    if k=='name' and isinstance(v,str):
                        function_name=key=='function' and (tool_definition or v in TOOLS and 'arguments' in obj)
                        observation_name=v in TOOLS and 'args' in obj and ('result' in obj or 'call_id' in obj)
                        definition_name=key in ('catalog','definitions') and v==self.catalog_labels.get(obj.get('id'))
                        dimension_name=v==self.dimension_labels.get(obj.get('id')) and 'kind' in obj
                        if function_name or observation_name or definition_name or dimension_name:
                            out[k]=self.scrub(v);continue
                    instance_kind=self.instance_kind(obj,k,semantic)
                    if instance_kind in PERSONAL:
                        out[k]=self.private_value(v,instance_kind)
                        continue
                    v=self.tag_quote(obj,k,v)
                out[k]=self.transport(v,key=k,schema=schema_here,parent=key,semantic=child_semantic,tool_definition=tool_definition)
            checked={}
            for k,v in out.items():
                safe_key=self.scrub(k) if isinstance(k,str) else k
                if safe_key in checked or schema and safe_key!=k:raise ValueError('W06_UNSAFE_STRUCTURAL_KEY')
                checked[safe_key]=v
            return checked
        if not isinstance(obj,str):return obj
        if key in {'content','arguments','text'}:
            stripped=obj.lstrip()
            if stripped.startswith(('{','[')):
                try: parsed=json.loads(obj)
                except ValueError:
                    if key=='arguments':raise ValueError('W06_UNSAFE_TOOL_ARGUMENTS')
                else:
                    if isinstance(parsed,(list,dict)):
                        return json.dumps(self.transport(parsed),ensure_ascii=False)
        if key in STORE_FIELDS:return self.scrub(obj,allow_stores=obj in self.store_names)
        return self.scrub(obj,allow_stores=key!='name')
