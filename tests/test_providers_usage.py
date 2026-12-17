from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path

import pytest

from bb_code import providers, usage
from bb_code.model_router import AnthropicClient, OpenAICompatibleClient, OllamaClient, ModelError
from bb_code.opencode_runner import runtime_config
from bb_code.settings import AgentSettings, load_settings
from bb_code.web_ui import model_client


@pytest.fixture
def keys(monkeypatch):
    store = {}
    class Keychain:
        def get_password(self,service,name): return store.get(name)
        def set_password(self,service,name,value): store[name]=value
        def delete_password(self,service,name): store.pop(name,None)
    monkeypatch.setattr(providers,'_keychain',lambda:Keychain())
    monkeypatch.setattr(providers.sys,'platform','darwin')
    monkeypatch.setattr(providers,'_SESSION_KEYS',{})
    for variable in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','XAI_API_KEY'):
        monkeypatch.delenv(variable,raising=False)
    return store


def test_api_keys_stay_out_of_settings_and_status(tmp_path,keys):
    secret='test-secret-not-a-real-key'
    providers.save_credential('anthropic',secret)
    assert keys['anthropic']==secret
    selected=providers.select_provider(tmp_path,'anthropic','claude-test')
    assert selected.provider=='anthropic'
    assert providers.credential('anthropic')==secret
    assert secret not in (tmp_path/'.bb/settings.json').read_text()
    assert secret not in (providers.data_directory()/'providers.json').read_text()
    assert secret not in json.dumps(providers.hub_status(selected))
    providers.delete_credential('anthropic')
    assert not providers.credential('anthropic')


def test_local_is_default_and_no_cloud_fallback(keys):
    settings=AgentSettings()
    assert settings.provider=='ollama'
    assert settings.ollama_url=='http://alderaan.home:11434'
    assert settings.model=='qwen2.5-coder:14b'
    with pytest.raises(ValueError,match='API key'):
        runtime_config(replace(settings,provider='xai'))
    assert model_client(settings).__class__ is OllamaClient


@pytest.mark.parametrize('provider,npm', [('openai','@ai-sdk/openai-compatible'),('xai','@ai-sdk/openai-compatible'),('anthropic','@ai-sdk/anthropic')])
def test_agent_uses_correct_sdk_and_fixed_cloud_endpoint(provider,npm,keys):
    providers.save_credential(provider,'key-for-'+provider)
    config=runtime_config(AgentSettings(provider=provider,model='test-model',api_base_url='https://wrong.invalid'))
    block=config['provider']['bb-code']
    assert block['npm']==npm
    assert block['options']['baseURL']==providers.PROVIDERS[provider]['base_url']
    assert block['options']['apiKey']=='key-for-'+provider


class Response:
    status_code=200
    def __init__(self,data):self.data=data
    def json(self):return self.data


def test_claude_messages_and_usage(monkeypatch,keys):
    providers.save_credential('anthropic','test-key')
    calls=[]
    def post(url,**kwargs):
        calls.append((url,kwargs))
        return Response({'content':[{'type':'text','text':'Answer'}], 'usage':{'input_tokens':100,'output_tokens':50,'cache_read_input_tokens':30,'cache_creation_input_tokens':20}})
    monkeypatch.setattr('bb_code.model_router.requests.post',post)
    assert AnthropicClient('claude-test').generate('hello')=='Answer'
    assert calls[0][0]=='https://api.anthropic.com/v1/messages'
    assert calls[0][1]['headers']['x-api-key']=='test-key'
    assert calls[0][1]['json']['max_tokens']==4096
    row=usage.summary()['groups'][0]
    assert row['input_tokens']==150 and row['output_tokens']==50


@pytest.mark.parametrize('provider',['openai','xai'])
def test_openai_compatible_usage_includes_cache_only_once(provider,monkeypatch,keys):
    providers.save_credential(provider,'test-key')
    def post(url,**kwargs):
        assert kwargs['headers']['Authorization']=='Bearer test-key'
        assert 'temperature' not in kwargs['json']
        return Response({'choices':[{'message':{'content':'Answer'}}], 'usage':{'prompt_tokens':100,'completion_tokens':40,'prompt_tokens_details':{'cached_tokens':80},'completion_tokens_details':{'reasoning_tokens':20}}})
    monkeypatch.setattr('bb_code.model_router.requests.post',post)
    assert model_client(AgentSettings(provider=provider,model='test-model')).generate('hello')=='Answer'
    row=usage.summary()['groups'][0]
    assert (row['input_tokens'],row['output_tokens'],row['cached_input_tokens'],row['reasoning_tokens'])==(100,40,80,20)


def test_runtime_polling_deduplicates_usage_and_updates_tokens():
    raw={'input':100,'output':20,'reasoning':5,'cache':{'read':30,'write':10}}
    for _ in range(5):usage.record('anthropic','claude',raw,event_id='run1-message1',run_id='run1',runtime=True)
    usage.record('anthropic','claude',{**raw,'output':30},event_id='run1-message1',runtime=True)
    data=usage.summary()
    assert len(data['recent'])==1
    assert data['groups'][0]['requests']==1
    assert data['groups'][0]['input_tokens']==140
    assert data['groups'][0]['output_tokens']==30


def test_usage_unknown_is_not_zero_and_filters_workspaces():
    usage.record('openai','test',None,workspace='/a')
    usage.record('ollama','local',{'prompt_eval_count':10,'eval_count':5},workspace='/b')
    row=usage.summary('/a')['groups'][0]
    assert row['input_tokens'] is None and row['unreported_requests']==1
    assert len(usage.summary('/b')['recent'])==1


def test_usage_ledger_accepts_concurrent_writers():
    def write(i):usage.record('ollama','local',{'prompt_eval_count':i,'eval_count':1},event_id=str(i))
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(write,range(20)))
    assert usage.summary()['groups'][0]['requests']==20
