"""Bounded, read-only Labs API adapter shared by the UI and local MCP worker.

API contract: Buildly-Labs/bb-agent-manager tools/buildly_labs.py and Labs
public_api.py. No background jobs, model calls, disk cache, or sync database.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

HOSTED = ('https://labs.buildly.io', 'https://productlabs.app')
MAX_RESPONSE = 2 * 1024 * 1024
KINDS = {'products', 'features', 'issues', 'punchlist', 'tasks', 'repositories'}


def base_url(value: str) -> str:
    """Accept HTTPS or loopback development servers without credentials."""
    value = str(value).strip().rstrip('/')
    p = urlsplit(value)
    if (p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password
            or p.query or p.fragment or any(c in value for c in '\r\n\0')
            or (p.scheme == 'http' and p.hostname not in {'localhost', '127.0.0.1', '::1'})):
        raise ValueError('Use an HTTPS Labs URL, or HTTP on localhost, without credentials or query parameters.')
    if p.path not in {'', '/api', '/api/v1'}:
        raise ValueError('Use the Labs site URL or its /api/v1 root.')
    return value.removesuffix('/api/v1').removesuffix('/api')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(base: str, token: str, endpoint: str, params: dict) -> dict:
    """One bounded GET. Never follow redirects with a credential attached."""
    if not token or len(token) > 4096 or any(c in token for c in '\r\n\0'):
        raise ValueError('Add a Labs API token in Labs settings or set LABS_API_TOKEN.')
    origin = base_url(base)
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}
    if origin in HOSTED:
        headers['X-API-Token'] = token
    request = Request(origin + '/api/v1/' + endpoint + '?' + urlencode(params), headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            deadline = time.monotonic() + 10
            data = bytearray()
            while len(data) <= MAX_RESPONSE:
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if time.monotonic() > deadline:
                    raise ValueError('Labs response timed out. Try a smaller page.')
            if len(data) > MAX_RESPONSE:
                raise ValueError('Labs response exceeds 2 MiB. Try a smaller page.')
            result = json.loads(data)
            if not isinstance(result, (dict, list)):
                raise ValueError('Labs returned an unexpected response.')
            return result
    except HTTPError as exc:
        messages = {401:'Labs token expired or was rejected.', 403:'Labs token lacks access. Check read:products and read:backlog scopes.',
                    404:'This Labs server does not expose this API endpoint.', 429:'Labs rate limit reached. Retry later.'}
        raise ValueError(messages.get(exc.code, f'Labs request failed (HTTP {exc.code}).')) from None
    except (URLError, TimeoutError, OSError):
        raise ValueError('Could not reach Labs within the request timeout.') from None
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError('Labs returned invalid JSON.') from None


def items(payload) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ('data', 'results', 'items', 'products', 'backlog', 'tasks'):
            if isinstance(payload.get(key), list):
                return [x for x in payload[key] if isinstance(x, dict)]
    raise ValueError('Labs returned an unsupported list format.')


def text(value, limit=8000):
    return str(value or '')[:limit]


def repositories(product: dict) -> list[str]:
    metadata = product.get('metadata') or {}
    if isinstance(metadata, str):
        try: metadata = json.loads(metadata)
        except ValueError: metadata = {}
    sources = [product, metadata] if isinstance(metadata, dict) else [product]
    urls = []
    for source in sources:
        for key in ('github_repo_url', 'repository_url', 'repo_url'):
            value = source.get(key)
            if isinstance(value, str):
                parsed = urlsplit(value)
                if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment:
                    urls.append(value[:2048])
    return sorted(set(urls))


def github_issue_link(item: dict) -> str | None:
    url = item.get("github_issue_url")
    if is_valid_github_issue_url(url):
        return url
    metadata = item.get("metadata")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return None
    if isinstance(metadata, dict):
        url = metadata.get("github_issue_url")
        if is_valid_github_issue_url(url):
            return url
    return None


def is_valid_github_issue_url(url: str) -> bool:
    return isinstance(url, str) and bool(re.fullmatch(
        r"https://github\.com/[a-zA-Z0-9][a-zA-Z0-9-]*/(?!\.{1,2}/)[a-zA-Z0-9_.-]+/issues/[1-9][0-9]*", url))


def fetch(base: str, token: str, kind: str, product_id: str = '', limit: int = 25, offset: int = 0) -> dict:
    """Fetch one page; filtered backlog pages retain the upstream next offset."""
    if kind not in KINDS:
        raise ValueError('Choose products, repositories, features, issues, punchlist, or tasks.')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError('Page size must be between 1 and 100.')
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 1000000:
        raise ValueError('Invalid page offset.')
    if not isinstance(product_id, str) or len(product_id) > 200:
        raise ValueError('Invalid product ID.')
    if kind not in {'products', 'repositories'} and not product_id:
        raise ValueError('Select a product first.')
    endpoint = 'products' if kind in {'products', 'repositories'} else 'backlog' if kind in {'features', 'issues'} else kind
    params = {'limit': limit, 'offset': offset}
    if product_id and endpoint != 'products': params['product_id'] = product_id
    # ProductLabs' OAuth wrapper accepts product_uuid and the team API uses product_id.
    if product_id and endpoint == 'backlog':
        params['product_uuid'] = product_id
    payload = get_json(base, token, endpoint, params)
    source = items(payload)[:limit]
    meta = payload.get('meta', {}) if isinstance(payload, dict) else {}
    if not isinstance(meta, dict): meta = {}
    more = bool(meta.get('has_more', len(source) == limit))
    rows = []
    for item in source:
        item_kind = str(item.get('item_type') or item.get('type') or '').lower()
        if kind not in {'products', 'repositories'} and any(
                item.get(key) and str(item[key]) != product_id for key in ('product_id', 'product_uuid')):
            continue
        if kind == 'features' and item_kind not in {'feature', 'epic'}: continue
        if kind == 'issues' and item_kind not in {'issue', 'bug'}: continue
        identifier = text(item.get('uuid') or item.get('id') or item.get('issue_uuid') or item.get('feature_uuid') or item.get('task_uuid') or item.get('punchlist_uuid') or (item.get('product_uuid') if kind in {'products', 'repositories'} else ''), 200)
        if kind == 'repositories' and product_id and identifier != product_id: continue
        row = {'id':identifier, 'title':text(item.get('title') or item.get('name') or item.get('product_name') or identifier, 300),
               'description':text(item.get('description') or item.get('summary')), 'status':text(item.get('status'),100),
               'type':item_kind or kind, 'product_id':text(item.get('product_uuid') or item.get('product_id') or product_id,200)}
        if kind in {'products', 'repositories'}:
            row['repositories'] = repositories(item)
            row['organization_uuid'] = text(item.get('organization_uuid') or item.get('organization_id'), 200)
            row['organization_name'] = text(item.get('organization_name'), 200)
        if kind == 'issues' and (link := github_issue_link(item)):
            row['github_issue_url'] = link
        rows.append(row)
    return {'items':rows, 'kind':kind, 'offset':offset, 'next_offset':offset + limit if more else None,
            'has_more':more, 'filtered_page':kind in {'features','issues'},
            'note':'Features and issues are filtered within this backlog page; use Next page even if this page has no matches.' if kind in {'features','issues'} else ''}
