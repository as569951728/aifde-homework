"""Provider response boundary and bounded, value-free failure diagnostics.

Only a verified positional `index` may be removed from a tool call. All other
fields still have to satisfy the canonical contract before the Agent sees them.
"""
from copy import deepcopy
import hashlib

from ..models import ModelError
from .budget import _usage_tokens


class ResponseContractError(ModelError):
    def __init__(self,code,reason,position=None):
        super().__init__(code)
        self.reason=reason
        self.position=position


def check(ok,code,reason,position=None):
    if not ok:raise ResponseContractError(code,reason,position)


def canonical_response(response,allowed_tools):
    invalid='W06_INVALID_MODEL_RESPONSE';tool='W06_EGRESS_TOOL_CALL'
    check(isinstance(response,dict),invalid,'response_type')
    choices=response.get('choices')
    check(isinstance(choices,list) and len(choices)==1,invalid,'choices_shape')
    choice=choices[0]
    check(isinstance(choice,dict),invalid,'choice_type')
    reply=choice.get('message')
    check(isinstance(reply,dict),invalid,'message_type')
    check(set(reply)<={'role','content','tool_calls','reasoning_content'},invalid,'message_fields')
    check(reply.get('role')=='assistant',invalid,'message_role')
    check(reply.get('content') is None or isinstance(reply.get('content'),str),invalid,'content_type')
    check(reply.get('reasoning_content') is None or isinstance(reply.get('reasoning_content'),str),invalid,'reasoning_type')
    canonical=deepcopy(response)
    result=canonical['choices'][0]['message']
    if 'tool_calls' in reply:
        calls=reply['tool_calls']
        check(isinstance(calls,list),tool,'calls_type')
        for position,call in enumerate(calls):
            check(isinstance(call,dict),tool,'call_type',position)
            check(set(call) in ({'id','type','function'},{'id','type','function','index'}),tool,'call_fields',position)
            if 'index' in call:
                check(type(call['index']) is int and call['index']==position,tool,'call_index',position)
            check(isinstance(call['id'],str),tool,'call_id',position)
            check(call['type']=='function',tool,'call_kind',position)
            function=call['function']
            check(isinstance(function,dict),tool,'function_type',position)
            check(set(function)=={'name','arguments'},tool,'function_fields',position)
            check(isinstance(function['name'],str) and function['name'] in allowed_tools,tool,'function_name',position)
            check(isinstance(function['arguments'],str),tool,'arguments_type',position)
            result['tool_calls'][position].pop('index',None)
    finish=choice.get('finish_reason')
    check(isinstance(finish,str) and finish in ('stop','tool_calls','length'),
          'W06_INVALID_FINISH_REASON','finish_value')
    check(finish!='tool_calls' or bool(result.get('tool_calls')),
          'W06_INVALID_FINISH_REASON','finish_requires_calls')
    check(finish!='stop' or not result.get('tool_calls'),
          'W06_INVALID_FINISH_REASON','stop_with_calls')
    return canonical


def kind(value):
    if value is None:return 'null'
    for cls,label in ((bool,'boolean'),(int,'integer'),(float,'number'),(str,'string'),(dict,'object'),(list,'array')):
        if type(value) is cls:return label
    return 'other'


def fields(value,names):
    if not isinstance(value,dict):return {'type':kind(value)}
    return {'type':'object','fields':{n:kind(value[n]) if n in value else 'absent' for n in names},
            'unknown_field_count':len(set(value)-set(names))}


def provider_identifiers(response,headers):
    identifiers={}
    if isinstance(headers,dict):
        for name in ('x-request-id','request-id'):
            value=headers.get(name)
            if isinstance(value,str) and len(value)<=512:
                identifiers[name]=hashlib.sha256(value.encode()).hexdigest()
    if isinstance(response,dict):
        value=response.get('id')
        if isinstance(value,str) and len(value)<=512:
            identifiers['response-id']=hashlib.sha256(value.encode()).hexdigest()
    return identifiers or None


def response_diagnostic(response,headers):
    """Never serialize model text, argument values, unknown keys or raw IDs."""
    summary={'response_type':kind(response)}
    usage=None
    if isinstance(response,dict):
        tokens=_usage_tokens(response.get('usage'))
        if tokens is not None:usage=dict(zip(('prompt_tokens','completion_tokens','total_tokens'),tokens))
        choices=response.get('choices')
        summary['choices_type']=kind(choices)
        if isinstance(choices,list):
            summary['choice_count']=len(choices)
            if choices:
                choice=choices[0];summary['choice_type']=kind(choice)
                if isinstance(choice,dict):
                    finish=choice.get('finish_reason')
                    summary['finish_reason']=finish if isinstance(finish,str) and finish in (
                        'stop','tool_calls','length','content_filter','insufficient_system_resource','aborted') else 'unrecognized'
                    message=choice.get('message')
                    summary['message']=fields(message,('role','content','tool_calls','reasoning_content'))
                    if isinstance(message,dict) and isinstance(message.get('tool_calls'),list):
                        calls=message['tool_calls'];summary['call_count']=len(calls)
                        summary['call_shapes']=[]
                        # Bound size even for a malicious response; field names come only from our schema.
                        for call in calls[:32]:
                            shape=fields(call,('id','type','function','index'))
                            if isinstance(call,dict):shape['function']=fields(call.get('function'),('name','arguments'))
                            summary['call_shapes'].append(shape)
                        summary['call_shapes_truncated']=len(calls)>32
    return {'shape':summary,'validated_usage':usage,
            'provider_identifiers_sha256':provider_identifiers(response,headers),
            'usage_basis':'structural_token_check_only_not_provider_bill',
            'raw_response_saved':False}
