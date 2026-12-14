import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from bb_code.focused import generate
from bb_code.settings import AgentSettings

base = Path(sys.argv[1]).resolve()
python = sys.argv[2]
endpoint = sys.argv[3]
out = Path(tempfile.mkdtemp(prefix="bcode-eval-"))
print(out, flush=True)
prompt = """Write only Python module grants/adapter.py. Implement partner_rows(fetch, program_id: int) -> list[dict[str,str]] for a Django multi-grant Program reporting import. Call the supplied authenticated HTTPS client fetch(program_id) once to obtain parsed JSON dict {"results":[{...}]}. Reject with ValueError malformed payloads, empty or >500 rows, non-dict rows, missing or mismatched program_id (strict int), inconsistent headers, blank keys, nested values, booleans and non-finite numbers. Drop program_id and keep all other named columns for user mapping. Require at least one remaining column. Convert int, float, Decimal and str to strings, preserve zero, None becomes empty string. No side effects, no examples."""
test = """from grants.adapter import partner_rows
import pytest
from decimal import Decimal
def test_valid_partner():
    calls=[]
    def fetch(i):
        calls.append(i)
        return {'results':[dict(program_id=1,count=0,n=None,value=Decimal('3.20'))]}
    assert partner_rows(fetch,1)==[dict(count='0',n='',value='3.20')]
    assert calls==[1]
@pytest.mark.parametrize('rows',[None, [], [{}], [1], [dict(program_id=1)], [dict(program_id=1,n=1)]*501,[dict(program_id=1,n=1),dict(program_id=1,x=1)], *[[dict(program_id=i,n=1)] for i in [True,2,'1']], *[[dict(program_id=1,n=x)] for x in [[],{},True,float('nan')]]])
def test_invalid_partner(rows):
    with pytest.raises(ValueError):partner_rows(lambda i:{'results':rows},1)
"""
for index, model in enumerate(sys.argv[4:]):
    d = out / str(index)
    shutil.copytree(
        base,
        d,
        ignore=shutil.ignore_patterns(
            ".*", "*.sqlite3", "__pycache__", "staticfiles", "*.egg-info"
        ),
    )
    (d / "tests/test_adapter.py").write_text(test)
    feedback = ""
    for i in range(3):
        print(model, i, flush=True)
        try:
            code = generate(
                AgentSettings(ollama_url=endpoint, model=model),
                prompt + feedback,
            )
            (d / "grants/adapter.py").write_text(code)
            r = subprocess.run(
                [
                    python,
                    "-m",
                    "pytest",
                    "-q",
                ],
                cwd=d,
                check=False,
                capture_output=True,
                text=True,
                timeout=100,
            )
            print(r.stdout[-600:], r.stderr[-150:], flush=True)
            if not r.returncode:
                break
            feedback = "\nFix this attempt:\n" + code + "\n" + r.stdout[-1800:]
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(exc, flush=True)
