"""Exercise the real worker with an in-memory opener, plus real process IPC."""
import http.client
import json
import socket
import ssl
import time
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
import pytest
from fde_product.w06 import egress
from fde_product.w06.transport_diagnostics import TransportFailure,diagnostic

class Pipe:
    def __init__(self):self.sent=[];self.closed=False
    def send_bytes(self,value):self.sent.append(value)
    def recv_bytes(self,limit):return b'GO'
    def poll(self,timeout):return True
    def close(self):self.closed=True

@pytest.mark.parametrize('phase,exception,category,code',[
    ('http_open',URLError(socket.gaierror(-2,'SYNTHETIC_PRIVATE_HOST')),'dns','W06_TRANSPORT_DNS_FAILED'),
    ('http_open',URLError(ssl.SSLError('SYNTHETIC_PRIVATE_CERT')),'tls','W06_TRANSPORT_TLS_FAILED'),
    ('http_open',HTTPError('https://private.invalid','429','SYNTHETIC_PRIVATE_HTTP',{},None),'http','W06_TRANSPORT_OR_EVIDENCE_FAILED'),
    ('http_open',HTTPError('https://private.invalid',503,'SYNTHETIC_PRIVATE_HTTP',{},None),'http','MODEL_HTTP_503'),
    ('response_read',TimeoutError('SYNTHETIC_PRIVATE_ERROR'),'timeout','MODEL_TIMEOUT'),
    ('response_read',http.client.IncompleteRead(b'SYNTHETIC_PRIVATE_RAW',500),'incomplete_read','W06_TRANSPORT_INCOMPLETE_READ'),
    ('response_read',ConnectionResetError('SYNTHETIC_PRIVATE_ERROR'),'connection','W06_TRANSPORT_CONNECTION_FAILED'),
    ('response_decode',b'SYNTHETIC_PRIVATE_RAW','invalid_json','W06_TRANSPORT_INVALID_JSON'),
    ('response_decode',b'\xffSYNTHETIC_PRIVATE_RAW','invalid_encoding','W06_TRANSPORT_INVALID_ENCODING'),
])
def test_worker_preserves_only_phase_and_category(monkeypatch,phase,exception,category,code):
    class Response:
        headers={'x-request-id':'SYNTHETIC_PRIVATE_HEADER'}
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,limit):
            if phase=='response_read':raise exception
            return exception
    def open_(req,timeout):
        if phase=='http_open':raise exception
        return Response()
    monkeypatch.setattr(egress.request,'build_opener',lambda *args:SimpleNamespace(open=open_))
    pipe=Pipe(); egress._https_worker(pipe,b'{}','SYNTHETIC_PRIVATE_KEY',1,time.monotonic()+1)
    packet=json.loads(pipe.sent[-1]); d=packet['diagnostic']
    assert packet['error']==code and d['stage']==phase and d['category']==category
    assert d['http_status']==(503 if code=='MODEL_HTTP_503' else None)
    assert pipe.sent[0]==b'READY' and pipe.closed
    assert 'SYNTHETIC_PRIVATE' not in json.dumps(packet)

def error_worker(pipe,body,key,timeout,deadline):
    pipe.send_bytes(b'READY')
    if pipe.poll(2) and pipe.recv_bytes(8)==b'GO':
        pipe.send_bytes(b'{"error":"W06_TRANSPORT_INVALID_JSON","diagnostic":{"stage":"response_decode","category":"invalid_json","http_status":null}}')
    pipe.close()

def test_parent_receives_safe_worker_phase_across_process(monkeypatch):
    monkeypatch.setattr(egress,'_https_worker',error_worker); granted=[]
    with pytest.raises(TransportFailure) as found:
        egress.isolated_https(b'{}','SYNTHETIC_KEY',3,lambda:granted.append(True))
    assert granted==[True]
    assert found.value.code=='W06_TRANSPORT_INVALID_JSON'
    assert diagnostic(found.value,'transport')=={'stage':'response_decode','category':'invalid_json','http_status':None}

def test_unrecognized_diagnostic_values_cannot_escape():
    value=TransportFailure('W06_TRANSPORT_OR_EVIDENCE_FAILED','SYNTHETIC_PRIVATE_PHASE','SYNTHETIC_PRIVATE_CATEGORY','SYNTHETIC_PRIVATE_STATUS')
    assert diagnostic(value,'transport')=={'stage':'transport','category':'unexpected','http_status':None}
