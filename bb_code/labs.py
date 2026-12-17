"""Optional Labs configuration and project bindings; credentials stay in Keychain."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import threading
from . import labs_oauth, providers
from .labs_client import HOSTED, base_url, fetch

_LOCK = threading.RLock()


def _read():
    try:
        return json.loads((providers.data_directory() / 'labs.json').read_text())
    except (OSError, ValueError):
        return {'base_url':os.getenv('LABS_BASE_URL', 'https://productlabs.app'), 'projects':{}}


def _account(base):
    # Keep the original Labs Keychain identity when using the new domain.
    if base_url(base) in HOSTED:
        base = HOSTED[0]
    return 'labs:' + hashlib.sha256(base.encode()).hexdigest()[:24]


def _token(base):
    hosted = base_url(base) in HOSTED
    if hosted and (access := labs_oauth.token()):
        return access
    if hosted and not os.getenv('LABS_API_TOKEN') and os.getenv('LABS_API_KEY'):
        return os.environ['LABS_API_KEY']
    token = providers.credential(_account(base), 'LABS_API_TOKEN')
    if token or not hosted:
        return token
    # Match bb-agent-manager's last resort, never a file in the project.
    path = Path.home() / '.buildly' / 'token'
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 4098:
            return ''
        with path.open(encoding='utf-8') as stream:
            token = stream.read(4099).strip()
    except (OSError, UnicodeError):
        return ''
    return token if len(token) <= 4096 and not any(c.isspace() or c == '\0' for c in token) else ''


def config(root: Path):
    with _LOCK:
        data = _read()
        project = data.get('projects', {}).get(str(root.resolve()), {})
        return {'base_url':data['base_url'], 'product_id':project.get('product_id',''),
                'organization_id':project.get('organization_id',''),
                'enabled':project.get('enabled',False), 'workspace':str(root.resolve()),
                'oauth':labs_oauth.status() if base_url(data['base_url']) in HOSTED else 'unsupported',
                'credential_available':bool(_token(data['base_url'])),
                'links':data.get('projects',{})}


def save(root: Path, payload: dict):
    with _LOCK:
        data = _read()
        base = base_url(payload.get('base_url',data['base_url']))
        product = str(payload.get('product_id','')).strip()
        if len(product)>200 or any(c in product for c in '\r\n\0'): raise ValueError('Invalid product ID.')
        if not isinstance(payload.get('enabled',False), bool): raise ValueError('Enabled must be true or false.')
        organization = str(payload.get('organization_id') or '').strip() if product else ''
        if organization:
            if base != data['base_url']:
                raise ValueError('Save the new server before linking a product.')
            rows = _catalog(base, _token(base))
            if not any(row['id'] == product and row['organization_uuid'] == organization for row in rows):
                raise ValueError('This product is not available in the selected organization.')
        # Endpoint changes invalidate all old product bindings and opt-ins.
        if base != data['base_url']: data['projects'] = {}
        data['base_url'] = base
        data.setdefault('projects',{})[str(root.resolve())] = {'product_id':product,'organization_id':organization,'enabled':payload.get('enabled',False)}
        path = providers.data_directory() / 'labs.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data,indent=2));temporary.chmod(0o600);temporary.replace(path)
        return config(root)


def key(root, payload):
    with _LOCK:
        base = _read()['base_url']; account = _account(base)
        token = str(payload.get('key','')).strip()
        if payload.get('remove'):
            providers._SESSION_KEYS.pop(account,None)
            import sys
            if sys.platform == 'darwin':
                try:
                    if providers._keychain().get_password(providers.SERVICE,account):
                        providers._keychain().delete_password(providers.SERVICE,account)
                except Exception: raise ValueError('Could not remove the Labs token from Keychain.') from None
            return config(root)
        if not token or len(token)>4096 or any(c in token for c in '\r\n\0'): raise ValueError('Enter a valid Labs token.')
        if payload.get('remember'):
            import sys
            if sys.platform != 'darwin': raise ValueError('Use session storage or LABS_API_TOKEN on this platform.')
            try: providers._keychain().set_password(providers.SERVICE,account,token)
            except Exception: raise ValueError('Could not store Labs token in Keychain.') from None
        providers._SESSION_KEYS[account] = token
        return config(root)


def organization_options(rows):
    options = {}
    for row in rows:
        org_uuid = row.get('organization_uuid') or ''
        org_name = row.get('organization_name')
        if org_uuid not in options or org_name:
            options[org_uuid] = {
                'id': org_uuid,
                'name': (org_name or f'Organization {org_uuid[:8]}') if org_uuid else 'Unspecified'
            }
    return sorted(options.values(), key=lambda x: (x['name'].casefold(), x['id']))


def _catalog(base, token):
    rows = []
    for offset in range(0, 1000, 100):
        page = fetch(base, token, 'products', limit=100, offset=offset)
        rows.extend(page['items'])
        if not page['has_more']:
            return rows
    raise ValueError('More than 1,000 products. Narrow access before browsing organizations.')


def browse(root, payload):
    with _LOCK:
        data = _read();base = data['base_url']
        token = _token(base)
        product = payload.get('product_id',data.get('projects',{}).get(str(root.resolve()),{}).get('product_id',''))
    if payload.get('kind') == 'products' and payload.get('group_by_organization'):
        rows = _catalog(base, token)
        options = organization_options(rows)
        selected = payload.get('organization_id')
        if len(options) == 1:
            selected = options[0]['id']
        if not any(org['id'] == selected for org in options):
            selected = None
        filtered = [row for row in rows if row['organization_uuid'] == selected]
        offset = payload.get('offset', 0)
        if type(offset) is not int or offset < 0:
            raise ValueError('Invalid offset.')
        more = offset + 25 < len(filtered)
        return dict(kind='products', organizations=options, organization_id=selected,
                    items=filtered[offset:offset+25], offset=offset, has_more=more,
                    next_offset=offset+25 if more else None)
    return fetch(base,token,payload.get('kind','products'),product,payload.get('limit',25),payload.get('offset',0))


def runtime_server(root):
    """No process or token lookup when this project's Labs MCP is disabled."""
    with _LOCK:
        data = _read();project = data.get('projects',{}).get(str(root.resolve()),{})
        if not project.get('enabled'): return {}
        token = _token(data['base_url'])
        if not token: raise ValueError('Add a Labs token, or disable Labs MCP for this project.')
        from .subprocess_entry import worker_command
        return {'buildly_labs':{'type':'local','enabled':True,'timeout':25000,
            'command':worker_command('bb_code.labs_mcp'),
            'environment':{'LABS_BASE_URL':data['base_url'],'LABS_API_TOKEN':token,'BUILDLY_PRODUCT_UUID':project.get('product_id','')}}}


def oauth(root, payload):
    with _LOCK:
        if base_url(_read()['base_url']) not in HOSTED:
            raise ValueError('Sign in with Buildly is available on hosted Labs only.')
        if payload.get('action') == 'start':
            labs_oauth.start()
        elif payload.get('action') == 'logout':
            labs_oauth.sign_out()
        else:
            raise ValueError('Unknown sign-in action.')
        return config(root)
