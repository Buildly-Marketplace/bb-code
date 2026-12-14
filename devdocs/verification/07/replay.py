"""Contract-guided replay. Run only in a disposable copy of pre-Programs modern/."""

import os
import subprocess
import sys
from pathlib import Path

from bb_code.focused import artifact
from bb_code.settings import AgentSettings

root = Path.cwd()
python = sys.argv[1]
if not (root / "manage.py").is_file() or not (root / ".benchmark-copy").is_file():
    raise SystemExit("Use only a disposable modern copy with .benchmark-copy marker")
settings = AgentSettings(ollama_url=sys.argv[2], model=sys.argv[3])
contract = Path(sys.argv[4]).read_text()
models = root / "grants/models.py"
urls = root / "grants/urls.py"
tests = root / "tests/test_programs.py"


def run(*args):
    r = subprocess.run(
        [python, *args], capture_output=True, text=True, timeout=160, check=False
    )
    print((r.stdout + r.stderr)[-160:], flush=True)
    if r.returncode:
        error = (r.stdout + r.stderr).split("warnings summary")[0][-1850:]
        print(error[:600], flush=True)
        raise ValueError(error)


def check(*cases):
    run(
        "-m",
        "pytest",
        "-q",
        "-x",
        "--tb=short",
        *(["tests/test_routes.py"] if Path("grants/program_ui.py").exists() else []),
        *(["tests/test_preview.py"] if "access" in cases else []),
        "tests/test_metrics.py",
        "tests/test_workflows.py",
        *[f"tests/test_programs.py::test_{c}" for c in cases],
    )


def schema():
    import ast

    names = [
        n.name
        for n in ast.parse(models.read_text()).body
        if isinstance(n, ast.ClassDef)
    ]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate model. Output ONLY five new Program classes.")
    run("manage.py", "makemigrations", "grants", "--noinput")
    run(
        "-m",
        "pytest",
        "-q",
        "--tb=short",
        "tests/test_programs.py::test_funding",
        "tests/test_freeze.py",
    )
    check("funding")


if not tests.exists():
    check()
    tests.write_text(contract)
Path("tests/test_freeze.py").write_text("""import pytest
from django.core.exceptions import ValidationError
from grants.models import Program,ProgramReport
def test_freeze(workspace):
 _,org,d,g=workspace
 p=Program.objects.create(organization=org,title='Test',amount=500,start_date=g.start_date,end_date=g.end_date)
 item=ProgramReport.objects.create(program=p,donor=d,start=p.start_date,end=p.end_date,due=p.end_date,narrative="Initial")
 item.snapshot={'contacts':1}
 item.save()
 item.refresh_from_db()
 assert item.snapshot=={'contacts':1}
 item.snapshot={}
 with pytest.raises(ValidationError):item.save()
""")
specs = {
    "Program": "organization ForeignKey Organization CASCADE, title CharField, start_date and end_date DateField, amount DecimalField 16,2, currency CharField 3 default USD. No grant field. No custom validation.",
    "ProgramFunding": "program FK Program related_name funding, grant FK Grant, amount DecimalField 16,2. UniqueConstraint program and grant. clean raises ValidationError if self.program.organization_id differs from self.grant.organization_id OR currencies differ. MUST override save calling self.full_clean() before super().save for duplicate detection.",
    "ProgramKPI": "program FK Program related_name indicators, name CharField, unit CharField, baseline and target DecimalField 16,2, aggregation CharField choices sum/latest/average default latest.",
    "ProgramResult": "program FK Program related_name results, date DateField, location CharField, beneficiaries PositiveIntegerField, source CharField, reference CharField, kpi ForeignKey ProgramKPI related_name results null=True blank=True, value DecimalField 16,2 null=True blank=True. UniqueConstraint program source reference. clean raises ValidationError for different kpi program. save calls self.full_clean before super().save.",
    "ProgramReport": "program FK Program related_name reports, donor FK Donor, start end due DateField, narrative TextField blank=True, snapshot JSONField default=dict blank=True. Override save to raise ValidationError when self.pk and ProgramReport.objects.get(pk=self.pk).snapshot is nonempty, else call super().save. An empty draft may be finalized. No other logic.",
}
for name, spec in specs.items():
    if "class " + name + "(" in models.read_text():
        continue

    def validate(name=name):
        prior = set(Path("grants/migrations").glob("*.py"))
        try:
            run("-m", "ruff", "check", "--select", "F821", "grants/models.py")
            run("manage.py", "makemigrations", "grants", "--noinput")
            if name == "ProgramReport":
                schema()
            else:
                run(
                    "-m",
                    "pytest",
                    "-q",
                    "tests/test_metrics.py",
                    "tests/test_workflows.py",
                )
        except Exception:
            for migration in set(Path("grants/migrations").glob("*.py")) - prior:
                migration.unlink()
            raise

    print(name, flush=True)
    artifact(
        AgentSettings(
            ollama_url=sys.argv[2], model=os.getenv("BCODE_SCHEMA_MODEL", sys.argv[3])
        ),
        root,
        "grants/models.py",
        f"""Only write class {name}(models.Model) to append to an existing Django 5.2 models.py. No imports. django.db.models as models, Decimal, ValidationError, Organization, Donor, Grant and earlier models already defined. Use exactly the following fields, no others. FK means ForeignKey with on_delete=models.CASCADE. {spec}""",
        validate,
        append=True,
        classes=(name,),
        limit=950,
        retries=5,
    )
common = """Django 5.2 in package grants. Include all imports, import explicitly from .models. No URL patterns. Decorate every view with @workspace from .views which sets request.organization. from .views import editable, context. Call editable(request) to enforce write permission. Scope all object lookup to request.organization. Use render(request, template_name, context(request, ...)). No markdown. """
Path("tests/test_routes.py").write_text("""from grants.models import Membership,Program
def test_routes(signed_in,workspace):
 c=signed_in
 assert c.get('/programs/').status_code==200
 r=c.post('/programs/new/',dict(title='North',amount=200,currency='USD',start_date='2026-01-01',end_date='2026-12-31'))
 assert r.status_code==302, r.context["form"].errors
 p=Program.objects.get()
 url=f'/programs/{p.pk}/'
 assert r.url==url
 assert c.post(url+'fund/',dict(grant=workspace[3].pk,amount=100)).status_code==302
 assert p.funding.count()==1
 for kind,field in [('fund','grant'),('schedule','donor'),('result','kpi')]:
    form=c.get(url+kind+'/').context['form']
    assert form.fields[field].queryset.query.where.children, f'{field} needs workspace filtering'
 assert c.post(url+'kpi/',dict(name='Delay',unit='days',baseline=10,target=2,aggregation='latest')).status_code==302
 assert b'No data' in c.get(url).content
 assert c.post(url+'result/',dict(date='2026-04-01',location='East',source='Field',reference='A',beneficiaries=24)).status_code==302
 assert b'24 beneficiary contacts' in c.get(url+'?location=East').content
 assert b'0 beneficiary contacts' in c.get(url+'?location=West').content
 assert c.post(url+'schedule/',dict(donor=workspace[2].pk,start='2026-04-01',end='2026-04-30',due='2026-05-10',narrative='April')).status_code==302
 Membership.objects.update(role='viewer')
 assert c.post(url+'result/',{}).status_code==403
""")


Path(
    "tests/test_preview.py"
).write_text("""from django.core.files.uploadedfile import SimpleUploadedFile
from grants.models import Program
def test_confirm(workspace,signed_in):
    _,org,_,g=workspace
    p=Program.objects.create(organization=org,title="Test",start_date=g.start_date,end_date=g.end_date,amount=200)
    url=f"/programs/{p.pk}/import/"
    r=signed_in.post(url,dict(source="Survey",file=SimpleUploadedFile("a.csv",b"dt,area,n,key\\n2026-02-01,East,3,A\\n")))
    assert 'token' in r.context, r.context.get('error')
    assert 'name="token"' in r.content.decode()
    for field in ("date","location","beneficiaries","reference","kpi","value"):
        assert f'name="{field}"' in r.content.decode(), "Expose fields and headers in template context after uploading"
    assert '>area<' in r.content.decode()
    r=signed_in.post(url,dict(token=r.context['token'],date="dt",location="area",beneficiaries="n",reference="key"))
    assert r.context.get("preview") and not p.results.exists(), r.context.get("error")
    assert 'name="token"' in r.content.decode()
    assert signed_in.post(url,dict(token=r.context["token"])).status_code==302
    assert p.results.get().beneficiaries==3
""")


def make(name, goal, routes, cases, extra=""):
    path = "grants/" + name + ".py"
    if Path(path).exists():
        try:
            check(*cases)
            return
        except ValueError as error:
            if name != "partner_import":
                raise
            former = Path(path).read_text()
            Path(path).rename(path + ".rejected")
            urls.write_text(urls.read_text().split("\nfrom . import " + name + "\n")[0])
            extra += (
                "\nRepair this previous version. "
                + str(error)[-700:]
                + "\n"
                + former[-3800:]
            )
    before = urls.read_text()

    def verify():
        from bb_code.focused import require_fragments

        if name == "partner_import":
            text = Path(path).read_text()
            if "len(list(reader))" in text or "Missing required fields" in text:
                raise ValueError(
                    "Never consume the CSV reader twice. Upload columns are arbitrary, keep every column, NO required columns until mapping POST."
                )
        if name == "program_ui":
            text = Path(path).read_text()
            if "__all__" in text:
                raise ValueError(
                    "Never use __all__ for forms. Explicit editable field lists for every kind are mandatory. Never include organization or program in editable fields."
                )
            if text.count(".queryset") < 1:
                raise ValueError(
                    "Set form.fields['grant'].queryset to Grant.objects.filter(organization=request.organization) for fund, restrict donor to Donor objects by organization for schedule and kpi to p.indicators.all() for result BEFORE form.is_valid()."
                )
            require_fragments(
                Path(path),
                [
                    "editable(request)",
                    "request.organization",
                    "queryset",
                    "get_object_or_404",
                    "instance=",
                    "aggregation",
                    "reference",
                    "narrative",
                ],
            )
        run("-m", "ruff", "check", "--select", "F821", path)
        urls.write_text(
            before
            + (
                "\nfrom . import program_browse\nurlpatterns += [path('programs/',program_browse.index),path('programs/<int:pk>/',program_browse.detail)]\n"
                if name == "program_ui"
                else ""
            )
            + f"\nfrom . import {name}\nurlpatterns += [\n"
            + "".join(
                f'    path("{url}", {name}.{view}),\n' for url, view in routes.items()
            )
            + "]\n"
        )
        try:
            check(*cases)
        except Exception:
            urls.write_text(before)
            raise

    prior = Path(path + ".rejected")
    if name == "program_ui":
        part = "grants/program_browse.py"
        if not Path(part).exists():

            def validate_browse():
                run("-m", "ruff", "check", "--select", "F821", part)
                text = Path(part).read_text()
                if "editable(" in text or "if " not in text:
                    raise ValueError(
                        "Read-only access required. Do not call editable. Filter location only if a nonempty value is supplied."
                    )
                run(
                    "manage.py",
                    "shell",
                    "-c",
                    "from grants.program_browse import index,detail",
                )

            artifact(
                settings,
                root,
                part,
                "Django 5.2 file. from .views import workspace, context. Decorate each function @workspace. No permission restrictions besides workspace. Implement only index(request) and detail(request,pk) for Program from .models. Use render(request, 'grants/program_ui.html',context(request, programs=...)) for index (filter on organization=request.organization), context(request,p=p,total=total) for detail. Compute sum of beneficiaries via built-in Python sum using p.results.all(), filter rows only if request.GET.get('location') nonempty. Empty is 0. Use get_object_or_404 organization=request.organization. Include all imports. No edit view.",
                validate_browse,
                limit=900,
            )
        goal = """Implement ONLY @workspace def edit(request,kind,pk=None) to CREATE, never edit existing rows. editable(request) for all kinds. Use django.forms.modelform_factory. From .models import Program,ProgramFunding,ProgramKPI,ProgramResult,ProgramReport,Grant,Donor. If kind == 'new', instance=Program(organization=request.organization), fields title amount currency start_date end_date. For all other kinds pk ALWAYS identifies a Program, fetch p=get_object_or_404(Program, pk=pk, organization=request.organization) and construct a NEW child(program=p). Field lists by kind fund ProgramFunding grant amount; kpi ProgramKPI name unit baseline target aggregation; result ProgramResult date location source reference beneficiaries kpi value; schedule ProgramReport donor start end due narrative. Bind POST or None with instance. On valid save assign obj=form.save(), redirect literal f'/programs/{obj.pk if kind=="new" else pk}/'. Otherwise render grants/program_ui.html with form."""
    artifact(
        settings,
        root,
        path,
        common
        + goal
        + " Keep concise. No docstrings or comments. Never invent imports. import from .models using exact names. No forms.py additions.",
        verify,
        context=extra[:7500],
        limit=2400,
        seed=prior.read_text() if prior.is_file() else None,
        retries=6,
    )


def template(name, goal):
    path = "grants/templates/grants/" + name + ".html"

    def validate():
        from bb_code.focused import require_fragments

        if name == "import_partner":
            import re

            if re.search(r"<select[^>]*required", Path(path).read_text()):
                raise ValueError(
                    "Remove required from all column select elements. KPI and value are optional."
                )

        require_fragments(
            Path(path),
            {
                "program_ui": [
                    "csrf_token",
                    "form",
                    "total",
                    "beneficiary contacts",
                    "No data",
                    "/programs/new/",
                    "p.title",
                    "import/",
                    "fund/",
                    "schedule/",
                ],
                "import_partner": [
                    "csrf_token",
                    "preview",
                    'name="token"',
                    "{{ token }}",
                    "headers",
                    "error",
                    "file",
                    'name="source"',
                    "multipart/form-data",
                ],
                "program_report": [
                    "csrf_token",
                    "data.total",
                    "item.start",
                    "item.end",
                    "item.due }}",
                    "beneficiary contacts",
                    "progress",
                    "finalize/",
                ],
            }[name],
        )
        run(
            "manage.py",
            "shell",
            "-c",
            f"from django.template.loader import get_template;get_template('grants/{name}.html')",
        )

    if Path(path).exists():
        try:
            validate()
        except ValueError:
            Path(path).rename(path + ".rejected")
    if not Path(path).exists():
        artifact(
            settings,
            root,
            path,
            "Use exact case-sensitive text including {{ total }} beneficiary contacts for detail or {{ data.total }} beneficiary contacts for reports. No markup between number and phrase. Output only a Django HTML template extending grants/base.html block content. Use literal URL paths. "
            + goal,
            validate,
            limit=1300,
            retries=6,
        )


template(
    "program_ui",
    """Three modes REQUIRED in one template. {% if form %} csrf POST form.as_p {% elif p %} detail p.title {% else %} list {% endif %}. Context programs for list (links /programs/{{ p.pk }}/), or p for detail, or form for POST with csrf. List links /programs/new/. Detail show {{ total }} beneficiary contacts, location GET filter and for each k in p.indicators.all show name and literal No data if no results. Show p.funding.all with grant title and amount. Show latest KPI values via k.results.last.value, only show No data if no result exists. Link relative fund/, kpi/, result/, schedule/, import/ and /program-reports/{{ r.pk }}/ for r in p.reports.all using r.donor and r.due as label. Use can_edit.""",
)
make(
    "program_ui",
    """Use django.shortcuts render, redirect, get_object_or_404. Models in .models: Program, ProgramKPI, ProgramResult, ProgramFunding, ProgramReport, Grant, Donor. Never use __all__. Create a mapping of kind to (model class, explicit list of allowed fields). All fields in the following specification exist and are required except optional result kpi/value. No other fields. Implement EXACTLY these three Python views. index(request) lists Programs for org; detail(request,pk) gives p and total=sum beneficiaries p.results filtered by optional GET location default total zero. edit(request,kind,pk=None) handles GET and POST via django.forms.modelform_factory and instance=Program(organization=request.organization) or child(program=p). kind mapping new:Program fields title amount currency start_date end_date; fund:ProgramFunding grant amount; kpi:ProgramKPI name unit baseline target aggregation; result:ProgramResult date location source reference beneficiaries kpi value; schedule:ProgramReport donor start end due narrative. editable(request) first in edit. restrict form.fields grant and donor queryset by organization and kpi by program. save then redirect literal /programs/{program id}/ using new program.pk or pk. Template grants/program_ui.html supplied, pass programs for index, p and total for detail, form for edit.""",
    {
        "programs/new/": "edit, {'kind':'new'}",
        **{
            f"programs/<int:pk>/{k}/": "edit, {'kind':'" + k + "'}"
            for k in ("fund", "kpi", "result", "schedule")
        },
    },
    ["funding"],
    """Do NOT assume fields exist. MANDATORY: if 'grant' in form.fields: set form.fields['grant'].queryset from Grant filtered by organization=request.organization. SEPARATE if 'donor' in form.fields: set form.fields['donor'].queryset from Donor filtered on organization=request.organization. SEPARATE if 'kpi' in form.fields: set form.fields['kpi'].queryset to p.indicators.all(). Each field must have its own if guard. For new program all three keys are absent.""",
)
template(
    "import_partner",
    """Django template program CSV import. Select elements must never have the required attribute (kpi and value mapping optional). In the initial upload form include BOTH a required text input name="source" for the partner name and a required file input name="file" for CSV. All stages on same URL POST multipart csrf. Always render a hidden input name="token" value="{{ token }}" when token is present, for BOTH preview and fields pages. preview is list of ProgramResult instances, show location, date, beneficiaries and reference for each. If preview show rows and hidden token with confirm button; elif fields show mapping selects named after each field with headers options and hidden token; else text field name="source" AND file field name="file". Display error. Leave every select optional. Use <option value="{{ header }}">{{ header }}</option>.""",
)
Path(
    "tests/test_parse.py"
).write_text("""from django.core.files.uploadedfile import SimpleUploadedFile
from grants.partner_rows import parse,build
from grants.models import Program
import pytest
def test_parse(workspace):
 _,org,d,g=workspace
 p=Program.objects.create(organization=org,title="Test",start_date=g.start_date,end_date=g.end_date,amount=300)
 rows=parse(SimpleUploadedFile("data.csv",b"key,dt,loc,n\\nA,2026-01-01,E,5\\n"))
 assert rows==[dict(key='A',dt='2026-01-01',loc='E',n='5')]
 mapping=dict(reference='key',date='dt',location='loc',beneficiaries='n',kpi='',value='')
 items=build(p,'Field',rows,mapping)
 assert items[0].beneficiaries==5 and items[0].pk is None
 with pytest.raises(ValueError):build(p,'Field',rows+rows,mapping)
""")
if not Path("grants/partner_rows.py").is_file():
    artifact(
        settings,
        root,
        "grants/partner_rows.py",
        """Implement ONLY parse(upload) and build(p,source,rows,mapping). parse returns nonempty list of up to 500 dicts with arbitrary headers from Django uploaded CSV <=100KB decoded utf-8-sig, via csv.DictReader(io.StringIO(...)); no field validation in parse. build returns list of unsaved .models.ProgramResult instances. For each row construct ProgramResult(program=p,source=source,date=date.fromisoformat(row[mapping['date']]),location=row[mapping['location']],beneficiaries=int(row[mapping['beneficiaries']]),reference=row[mapping['reference']],kpi=kpi,value=value). Both optional: kpi name from row.get(mapping.get('kpi',''),'') resolves to p.indicators.get(name=name) if nonempty else None; value from row.get(mapping.get('value',''),'') converted to Decimal if nonempty else None. If repeated reference in rows raise ValueError. Call full_clean on each, never save. Return list. Include imports. No views or tests.""",
        lambda: run("-m", "pytest", "-q", "--tb=short", "tests/test_parse.py"),
        limit=1200,
    )
make(
    "partner_import",
    """Implement only @workspace def ingest(request,pk). FIRST statement of function MUST be editable(request) unconditionally, before any code, outside try, even on GET. This raises PermissionDenied if viewer. Never catch it. from .partner_rows import parse,build. from .models import Program,ProgramResult. from django.core import signing. from django.db import IntegrityError, transaction. from django.core.exceptions import ValidationError, ObjectDoesNotExist. editable(request) even for GET. p=get_object_or_404(Program,pk=pk,organization=request.organization), ctx=context(request,p=p). fields=['date','location','beneficiaries','reference','kpi','value']. salt contains request.user.pk and p.pk. GET just render. POST: if 'file' in request.FILES, rows=parse(request.FILES['file']), set ctx.update(fields=fields,headers=list(rows[0]),token=signing.dumps([request.POST['source'],rows,None],salt=salt)). Else unpack source,rows,mapping from signing.loads(request.POST['token'],salt=salt,max_age=900) always exactly three elements. If mapping is None create mapping from POST get for each field, set ctx preview=build(p,source,rows,mapping) and ctx token=signing.dumps([source,rows,mapping],salt=salt) NEW token. Else (mapping is not None) confirm by ProgramResult.objects.bulk_create(build(p,source,rows,mapping)) in transaction.atomic, then redirect(f'/programs/{pk}/'). On invalid input including dates, ValidationError, duplicate reference, IntegrityError, KeyError, ObjectDoesNotExist, signing.BadSignature, ValueError set ctx['error'] and never save. render(request,'grants/import_partner.html',ctx). No other functions.""",
    {"programs/<int:pk>/import/": "ingest"},
    ["funding", "entry_and_mapping_errors", "access"],
    "parse(upload) returns list of dicts. build(p,source,rows,mapping) returns list of validated unsaved ProgramResult instances. Signed token ALWAYS contains exactly 3 elements. Upload signs [source,rows,None], preview signs [source,rows,mapping]. Never reuse the old upload token for confirmation. Use a try block covering all POST actions and except handling them. No extra context() positional arguments. Mapping page needs ctx['fields']=fields and ctx['headers']=list(rows[0]) on initial upload, not individual field values. VERY IMPORTANT call editable(request) as first line in ingest even GET. Unauthorized viewer GET must give 403.",
)
template(
    "program_report",
    """Donor report. Context item=ProgramReport and data dict with total, metrics list of {name, progress (percentage string including %)}. Show {{ data.total }} beneficiary contacts, {{ item.donor }}, {{ item.start }} to {{ item.end }}, due {{ item.due }}. Finalize POST relative finalize/ with csrf if can_edit and not item.snapshot.""",
)
Path(
    "tests/test_summary.py"
).write_text("""from grants.models import Program, ProgramKPI,ProgramReport,ProgramResult
from grants.program_summary import report_data
def test_summary(workspace):
 _,org,d,g=workspace
 p=Program.objects.create(organization=org,title='Impact',amount=500,start_date=g.start_date,end_date=g.end_date)
 k=ProgramKPI.objects.create(program=p,name='Delivery',unit='days',baseline=12,target=2,aggregation='latest')
 r=ProgramReport.objects.create(donor=d,program=p,start=g.start_date,end=g.end_date,due=g.end_date)
 ProgramResult.objects.create(program=p,date=g.start_date,location='Test',reference='id',source='SRC',beneficiaries=32,kpi=k,value=8)
 data=report_data(r)
 assert data['total']==32
 assert data['metrics'][0]['progress']=='40.0%'
""")
if not Path("grants/program_summary.py").exists():
    artifact(
        settings,
        root,
        "grants/program_summary.py",
        """Write only function report_data(item) plus imports. Django. Import Sum from django.db.models, aggregate and progress from .metrics. item is ProgramReport. rows=item.program.results.filter(date__range=(item.start,item.end)).order_by('date'). Total is sum beneficiaries default 0. For each k in item.program.indicators.all(), values=rows.filter(kpi=k).values_list('value',flat=True), actual=aggregate(values,k.aggregation), pct=progress(actual,k.baseline,k.target) returns Decimal percent rounded to one place or None. Return dict with total and metrics list of dicts with name=k.name and progress formatted f'{pct:.1f}%' or 'No data' when pct is None. No view or snapshot handling.""",
        lambda: run("-m", "pytest", "-q", "--tb=short", "tests/test_summary.py"),
        limit=800,
    )
make(
    "program_reports",
    """Import report_data from .program_summary. Import ProgramReport from .models. Define exactly two views @workspace report(request,pk) and @workspace finalize(request,pk). Load item=get_object_or_404(ProgramReport,pk=pk,program__organization=request.organization). report GET calls render(request,'grants/program_report.html',context(request,item=item,data=item.snapshot or report_data(item))). finalize POST only invokes editable(request) which raises if denied, with transaction.atomic lock via select_for_update, if not item.snapshot set item.snapshot=report_data(item) and item.save(). Redirect to named route report with pk=pk. Never call editable for GET. No other functions.""",
    {
        "program-reports/<int:pk>/": "report, name='report'",
        "program-reports/<int:pk>/finalize/": "finalize",
    },
    ["funding", "entry_and_mapping_errors", "access", "flow"],
    "report_data(item) is implemented in .program_summary. Do not redefine it.",
)
run("-m", "pytest", "-q")
