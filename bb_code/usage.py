"""Deduplicated provider-reported usage for calls made by bb-code only."""
from __future__ import annotations

from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
import math
from uuid import uuid4

from .providers import data_directory

CONTEXT = ContextVar('bb_code_usage_context', default={})


@contextmanager
def _connection():
    path = data_directory() / 'usage.sqlite3'
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('''CREATE TABLE IF NOT EXISTS usage (
        id TEXT PRIMARY KEY, recorded_at TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
        workspace TEXT NOT NULL, run_id TEXT, source TEXT NOT NULL, input_tokens INTEGER,
        output_tokens INTEGER, cached_input_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER)''')
    path.chmod(0o600)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def number(value):
    return max(0,int(value)) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else None


def normalize_usage(provider: str, raw: dict | None, *, runtime=False) -> dict:
    if not raw:
        return dict.fromkeys(('input_tokens','output_tokens','cached_input_tokens','cache_write_tokens','reasoning_tokens'))
    if runtime and not any(number(raw.get(k)) for k in ('input', 'output', 'reasoning', 'total')) and not any(number(v) for v in (raw.get('cache') or {}).values()):
        return normalize_usage(provider, None)
    if runtime:
        cache = raw.get('cache') or {}
        read,write = number(cache.get('read')) or 0,number(cache.get('write')) or 0
        # OpenCode 1.2.27 stores uncached input separately from cache reads/writes.
        input_tokens = (number(raw.get('input')) or 0) + read + write
        output = number(raw.get('output'))
        reasoning = number(raw.get('reasoning')) or 0
    elif provider == 'ollama':
        return {'input_tokens':number(raw.get('prompt_eval_count')), 'output_tokens':number(raw.get('eval_count')),
                'cached_input_tokens':None,'cache_write_tokens':None,'reasoning_tokens':None}
    elif provider == 'anthropic':
        read,write = number(raw.get('cache_read_input_tokens')) or 0,number(raw.get('cache_creation_input_tokens')) or 0
        input_tokens = (number(raw.get('input_tokens')) or 0) + read + write
        output = number(raw.get('output_tokens')); reasoning = None
    else:
        details=raw.get('prompt_tokens_details') or raw.get('input_tokens_details') or {}
        read,write=number(details.get('cached_tokens')) or 0,number(details.get('cache_write_tokens')) or 0
        input_tokens=number(raw.get('prompt_tokens',raw.get('input_tokens')))
        output=number(raw.get('completion_tokens',raw.get('output_tokens')))
        reasoning=number((raw.get('completion_tokens_details') or raw.get('output_tokens_details') or {}).get('reasoning_tokens'))
    return {'input_tokens':input_tokens,'output_tokens':output,'cached_input_tokens':read,'cache_write_tokens':write,'reasoning_tokens':reasoning}


def record(provider: str, model: str, raw: dict | None, *, event_id=None, run_id=None, workspace=None, source=None, runtime=False):
    context = CONTEXT.get()
    tokens = normalize_usage(provider,raw,runtime=runtime)
    values = {'id':event_id or str(uuid4()),'recorded_at':datetime.now(timezone.utc).isoformat(),
              'provider':provider,'model':model,'workspace':str(workspace or context.get('workspace','')),
              'run_id':run_id,'source':source or context.get('source','advice'),**tokens}
    with _connection() as connection:
        connection.execute('''INSERT INTO usage VALUES (:id,:recorded_at,:provider,:model,:workspace,:run_id,:source,
            :input_tokens,:output_tokens,:cached_input_tokens,:cache_write_tokens,:reasoning_tokens)
            ON CONFLICT(id) DO UPDATE SET input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens,
            cached_input_tokens=excluded.cached_input_tokens,cache_write_tokens=excluded.cache_write_tokens,
            reasoning_tokens=excluded.reasoning_tokens''', values)
    return tokens


def summary(workspace: str = '', since: str = '') -> dict:
    where=[];args=[]
    if workspace: where.append('workspace=?');args.append(workspace)
    if since: where.append('recorded_at>=?');args.append(since)
    clause=' WHERE '+' AND '.join(where) if where else ''
    with _connection() as connection:
        groups=[dict(row) for row in connection.execute('''SELECT provider,model,COUNT(*) AS requests,
            SUM(input_tokens) AS input_tokens,SUM(output_tokens) AS output_tokens,
            SUM(cached_input_tokens) AS cached_input_tokens,SUM(cache_write_tokens) AS cache_write_tokens,
            SUM(reasoning_tokens) AS reasoning_tokens,
            SUM(CASE WHEN input_tokens IS NULL OR output_tokens IS NULL THEN 1 ELSE 0 END) AS unreported_requests
            FROM usage'''+clause+' GROUP BY provider,model ORDER BY provider,model',args)]
        recent=[dict(row) for row in connection.execute('SELECT * FROM usage'+clause+' ORDER BY recorded_at DESC LIMIT 100',args)]
    return {'scope':'Calls made inside Buildly Code on this computer; not account-wide billing.', 'groups':groups,'recent':recent,
            'cost_note':'Token counts are provider-reported. Missing usage is shown as unknown; no bill or dollar estimate is inferred.'}
