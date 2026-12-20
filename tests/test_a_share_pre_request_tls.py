from __future__ import annotations

import http.client
import io
import json
import ssl
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from _paths import add_project_paths
add_project_paths()
from chan_recursive_engine.notify import telegram as tg


def test_tls_retry_proof_requires_initial_stdlib_header_connect(monkeypatch):
    source=Path(http.client.__file__).read_text(encoding='utf-8').splitlines()
    header_line=next(i for i,line in enumerate(source,1) if line.strip()=='self.send(msg)')
    body_line=next(i for i,line in enumerate(source,1) if line.strip()=='self.send(chunk)')
    names=['_send_output','send','connect','wrap_socket','_create','do_handshake']
    frames=[(SimpleNamespace(f_code=SimpleNamespace(co_filename=str(http.client.__file__ if i<3 else ssl.__file__),
                                                   co_name=name)),header_line if i==0 else 1)
            for i,name in enumerate(names)]
    monkeypatch.setattr(tg,'walk_tb',lambda tb:iter(frames))
    error=urllib.error.URLError(FileNotFoundError(2,'TLS setup'))
    assert tg._pre_request_tls_failure(error)
    frames[0]=(frames[0][0],body_line)
    assert not tg._pre_request_tls_failure(error)
    assert not tg._pre_request_tls_failure(urllib.error.URLError(TimeoutError('ambiguous')))


def test_client_retries_only_proven_pre_request_tls_and_never_response_reads(monkeypatch):
    calls=[]
    failures=[urllib.error.URLError(FileNotFoundError(2,'TLS setup'))]
    class Opener:
        def open(self,request,timeout):
            calls.append(request)
            if failures:
                raise failures.pop(0)
            return io.BytesIO(json.dumps({'ok':True,'result':{'message_id':1}}).encode())
    handlers=[]
    monkeypatch.setattr(tg.urllib.request,'build_opener',lambda handler:(handlers.append(handler) or Opener()))
    monkeypatch.setattr(tg,'_pre_request_tls_failure',lambda error:isinstance(error,urllib.error.URLError))
    monkeypatch.setattr(tg.time,'sleep',lambda delay:None)
    client=tg.TelegramClient(bot_token='test',chat_id='chat',pre_request_connect_attempts=3)
    assert client._request_json('sendMessage',{'text':'hello'})['ok'] is True
    assert len(calls)==2 and client.last_pre_request_connect_attempts==2
    assert isinstance(handlers[0],tg._NoTelegramRedirect)
    assert handlers[0].redirect_request(None,None,302,'',{},'https://example.com') is None
    calls.clear()
    class BrokenResponse(io.BytesIO):
        def read(self,*args):
            raise FileNotFoundError(2,'response read failure')
    def read_failure(request,timeout):
        calls.append(request)
        return BrokenResponse()
    monkeypatch.setattr(Opener,'open',lambda self,request,timeout:read_failure(request,timeout))
    with pytest.raises(tg.TelegramNotifyError):
        client._request_json('sendMessage',{'text':'hello'})
    assert len(calls)==1
    calls.clear()
    def redirect_failure(request,timeout):
        calls.append(request)
        raise urllib.error.HTTPError('https://example.com',302,'redirect',{},io.BytesIO(b'redirect'))
    monkeypatch.setattr(Opener,'open',lambda self,request,timeout:redirect_failure(request,timeout))
    with pytest.raises(tg.TelegramNotifyError):
        client._request_json('sendMessage',{'text':'hello'})
    assert len(calls)==1
