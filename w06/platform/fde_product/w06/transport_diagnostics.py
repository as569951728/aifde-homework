"""Closed-vocabulary failure diagnostics: never stringify an exception or response."""
import http.client
import json
import socket
import ssl
from urllib import error
from ..models import ModelError

STAGES = frozenset({'worker_start','worker_ready','send_grant','http_open','response_read',
    'response_decode','worker_result','worker_ipc','transport','request_admission','budget_reservation',
    'request_evidence','request_metadata','pre_transport_context','response_contract','usage_settlement',
    'response_receipt','post_response_context'})
CATEGORIES = frozenset({'http','dns','tls','timeout','connection','incomplete_read','invalid_json',
    'invalid_encoding','worker_closed','os_error','validation','unexpected'})

def category(exc):
    if isinstance(exc,error.HTTPError):return 'http'
    if isinstance(exc,error.URLError):
        # Do not copy the reason string; inspect only bounded built-in types.
        return category(exc.reason) if isinstance(exc.reason,BaseException) and not isinstance(exc.reason,error.URLError) else 'connection'
    if isinstance(exc,socket.gaierror):return 'dns'
    if isinstance(exc,ssl.SSLError):return 'tls'
    if isinstance(exc,TimeoutError):return 'timeout'
    if isinstance(exc,http.client.IncompleteRead):return 'incomplete_read'
    if isinstance(exc,ConnectionError):return 'connection'
    if isinstance(exc,json.JSONDecodeError):return 'invalid_json'
    if isinstance(exc,UnicodeError):return 'invalid_encoding'
    if isinstance(exc,EOFError):return 'worker_closed'
    if isinstance(exc,OSError):return 'os_error'
    if isinstance(exc,ModelError):
        return 'timeout' if exc.code in {'MODEL_TIMEOUT','MODEL_TURN_TIMEOUT'} else 'validation'
    return 'unexpected'

class TransportFailure(ModelError):
    def __init__(self,code,stage,kind,http_status=None):
        super().__init__(code)
        self.stage=stage if stage in STAGES else 'transport'
        self.category=kind if kind in CATEGORIES else 'unexpected'
        self.http_status=http_status if type(http_status) is int and 100<=http_status<=599 else None

def diagnostic(exc,stage):
    if type(exc) is TransportFailure:
        return {'stage':exc.stage if exc.stage in STAGES else 'transport',
                'category':exc.category if exc.category in CATEGORIES else 'unexpected',
                'http_status':exc.http_status if type(exc.http_status) is int and 100<=exc.http_status<=599 else None}
    return {'stage':stage if stage in STAGES else 'transport','category':category(exc),
            'http_status':exc.code if isinstance(exc,error.HTTPError) and type(exc.code) is int and 100<=exc.code<=599 else None}

def transport_code(exc):
    if isinstance(exc,ModelError):return exc.code
    if isinstance(exc,error.HTTPError) and type(exc.code) is int and 100<=exc.code<=599:return 'MODEL_HTTP_'+str(exc.code)
    return {'dns':'W06_TRANSPORT_DNS_FAILED','tls':'W06_TRANSPORT_TLS_FAILED','timeout':'MODEL_TIMEOUT',
            'connection':'W06_TRANSPORT_CONNECTION_FAILED','incomplete_read':'W06_TRANSPORT_INCOMPLETE_READ',
            'invalid_json':'W06_TRANSPORT_INVALID_JSON','invalid_encoding':'W06_TRANSPORT_INVALID_ENCODING',
            'worker_closed':'MODEL_TIMEOUT_OR_WORKER_FAILED'}.get(category(exc),'W06_TRANSPORT_OR_EVIDENCE_FAILED')
