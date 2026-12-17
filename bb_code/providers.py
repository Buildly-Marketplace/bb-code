"""Local-first provider profiles and credentials; secrets never enter settings JSON."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading

PROVIDERS = {
    'ollama': {'name':'Alderaan / Local Ollama', 'base_url':'http://alderaan.home:11434', 'env':'', 'local':True},
    'openai': {'name':'OpenAI', 'base_url':'https://api.openai.com/v1', 'env':'OPENAI_API_KEY', 'local':False},
    'anthropic': {'name':'Claude / Anthropic', 'base_url':'https://api.anthropic.com/v1', 'env':'ANTHROPIC_API_KEY', 'local':False},
    'xai': {'name':'Grok / xAI', 'base_url':'https://api.x.ai/v1', 'env':'XAI_API_KEY', 'local':False},
}
_LOCK = threading.RLock()
_SESSION_KEYS: dict[str, str] = {}
SERVICE = 'com.buildly.bb-code.providers'


def data_directory() -> Path:
    path = Path(os.environ.get('BB_CODE_DATA_DIR', str(Path.home() / '.bb-code'))).expanduser()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _keychain():
    from keyring.backends.macOS import Keyring
    return Keyring()


def credential(provider: str, env_var: str = '') -> str:
    if provider == 'ollama':
        return ''
    env_var = PROVIDERS.get(provider, {}).get('env') or env_var
    if env_var and os.getenv(env_var):
        return os.environ[env_var]
    with _LOCK:
        if provider in _SESSION_KEYS:
            return _SESSION_KEYS[provider]
        if sys.platform == 'darwin':
            try:
                return _keychain().get_password(SERVICE, provider) or ''
            except Exception:
                return ''
    return ''


def save_credential(provider: str, key: str, remember: bool = True) -> dict:
    if provider not in PROVIDERS or provider == 'ollama':
        raise ValueError('Choose OpenAI, Claude, or Grok')
    key = key.strip()
    if not key or len(key) > 4096 or any(c in key for c in '\r\n\0'):
        raise ValueError('Enter a valid API key')
    with _LOCK:
        if remember:
            if sys.platform != 'darwin':
                raise ValueError('Persistent keys use macOS Keychain. Use a session key or an environment variable on this platform.')
            try:
                _keychain().set_password(SERVICE, provider, key)
            except Exception as exc:
                raise ValueError('Could not save to macOS Keychain. Unlock your login keychain and try again.') from exc
        _SESSION_KEYS[provider] = key
    return {'configured':True, 'storage':'macOS Keychain' if remember else 'This backend session'}


def delete_credential(provider: str) -> dict:
    if provider not in PROVIDERS or provider == 'ollama':
        raise ValueError('Unknown cloud provider')
    with _LOCK:
        _SESSION_KEYS.pop(provider, None)
        if sys.platform == 'darwin':
            try:
                _keychain().delete_password(SERVICE, provider)
            except Exception:
                try:
                    remains = _keychain().get_password(SERVICE, provider)
                except Exception as exc:
                    raise ValueError('Could not access the login Keychain to remove this credential') from exc
                if remains:
                    raise ValueError('Could not remove the stored Keychain credential')
    return {'configured': bool(os.getenv(PROVIDERS[provider]['env'])), 'environment_override':bool(os.getenv(PROVIDERS[provider]['env']))}


def profiles() -> dict:
    path = data_directory() / 'providers.json'
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    return {name:{'model': saved.get(name, {}).get('model', 'qwen2.5-coder:14b' if name == 'ollama' else ''),
                  'base_url': saved.get(name, {}).get('base_url', data['base_url']) if name == 'ollama' else data['base_url']}
            for name,data in PROVIDERS.items()}


def save_profile(provider: str, model: str, base_url: str = '') -> dict:
    if provider not in PROVIDERS:
        raise ValueError('Unknown provider')
    if not model.strip() or len(model) > 200:
        raise ValueError('Choose a model first')
    if provider == 'ollama' and not base_url.startswith(('http://','https://')):
        raise ValueError('Enter an Ollama URL')
    with _LOCK:
        values = profiles()
        values[provider] = {'model':model.strip(), 'base_url':base_url.rstrip('/') if provider == 'ollama' else PROVIDERS[provider]['base_url']}
        path = data_directory() / 'providers.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(values, indent=2))
        temporary.chmod(0o600)
        temporary.replace(path)
    return values[provider]


def hub_status(active_settings) -> dict:
    configured = profiles()
    return {'active':active_settings.provider, 'active_model':active_settings.model, 'local_first':True,
            'persistent_keys_supported':sys.platform == 'darwin',
            'providers':[{'id':name,**data,**configured[name], 'configured':name == 'ollama' or bool(credential(name)),
                          'credential_source':'environment' if data['env'] and os.getenv(data['env']) else 'Keychain or session'}
                         for name,data in PROVIDERS.items()]}


def select_provider(root: Path, provider: str, model: str, base_url: str = '', timeout_seconds: int | None = None):
    from .settings import load_settings, save_settings
    if timeout_seconds is not None and timeout_seconds < 1:
        raise ValueError('Timeout must be positive')
    profile = save_profile(provider, model, base_url)
    if provider != 'ollama' and not credential(provider):
        raise ValueError('Add an API key before selecting this cloud provider')
    current = load_settings(root)
    updated = replace(current, provider=provider, model=profile['model'],
        timeout_seconds=timeout_seconds if timeout_seconds is not None else current.timeout_seconds,
        ollama_url=profile['base_url'] if provider == 'ollama' else current.ollama_url,
        api_base_url='' if provider == 'ollama' else PROVIDERS[provider]['base_url'],
        api_key_env_var=PROVIDERS[provider]['env'] or current.api_key_env_var)
    save_settings(root, updated)
    return updated
