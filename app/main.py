import asyncio, base64, binascii, io, json, os, secrets, time, uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel, Field

from . import places
from .enrich import Enricher
from .industries import INDUSTRIES

HERE = Path(__file__).parent
INDIA = json.loads((HERE / "india.json").read_text("utf-8"))
JOBS = {}
PASSWORD = os.environ.get("LEADAI_PASSWORD", "")
MAX_RUNNING, MAX_WAITING = 2, 5
slots = asyncio.Semaphore(MAX_RUNNING)


@asynccontextmanager
async def lifespan(app):
    app.state.enricher = Enricher()
    yield
    for j in JOBS.values():
        j["task"].cancel()
    await app.state.enricher.close()


app = FastAPI(title="LeadAI", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def allowed(header):
    """Any user name, one shared password."""
    try:
        kind, _, value = header.partition(" ")
        pw = base64.b64decode(value, validate=True).partition(b":")[2]
    except (binascii.Error, ValueError):
        return False
    return kind.lower() == "basic" and secrets.compare_digest(pw, PASSWORD.encode())


@app.middleware("http")
async def login(request: Request, call_next):
    if PASSWORD and request.url.path != "/healthz" and not allowed(request.headers.get("authorization", "")):
        await asyncio.sleep(0.5)  # slows down password guessing
        return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="LeadAI", charset="UTF-8"'})
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"ok": True}


class Search(BaseModel):
    state: str
    city: str
    area: str = ""
    industry: str = ""
    custom: str = Field("", max_length=100)
    radius: float = Field(3, ge=0.5, le=15)
    replaces: str = ""  # this page's previous search, stopped when a new one starts


def check_city(state, city):
    if city not in INDIA.get(state, []):
        raise HTTPException(400, "Choose a state and city from the list")


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


@app.get("/api/options")
def options():
    return {"states": INDIA, "industries": list(INDUSTRIES)}


@app.get("/api/areas")
async def areas(state: str, city: str):
    check_city(state, city)
    try:
        return [a["name"] for a in await places.list_areas(state, city)]
    except Exception as e:
        raise HTTPException(502, f"Area list unavailable: {e}")


async def run(job, s, enricher):
    try:
        async with slots:
            job.update(status="finding", start=time.time())
            await work(job, s, enricher)
    except asyncio.CancelledError:
        job.update(status="error", error="Search stopped")


async def work(job, s, enricher):
    try:
        geo = await places.locate_city(s.state, s.city)
        area = None
        if s.area:
            area = next((a for a in await places.list_areas(s.state, s.city) if a["name"] == s.area), None)
            if not area:
                raise ValueError("Choose an area from the list")
        rows = await asyncio.to_thread(places.find_companies, s.state, s.city, geo, s.industry, s.custom.strip(), area, s.radius)
        job.update(rows=rows, status="enriching", found_in=round(time.time() - job["start"], 1))

        async def one(i):
            try:
                await enricher.enrich(rows[i])
            except Exception as e:  # includes one site taking too long
                rows[i]["site_status"] = "unreachable"
                print("enrich failed", rows[i]["website"], repr(e)[:200])
            job["changed"].append(i)
        await asyncio.gather(*(one(i) for i in range(len(rows))))
        job["status"] = "done"
    except Exception as e:
        job.update(status="error", error=str(e) or type(e).__name__)
    job["took"] = round(time.time() - job["start"], 1)


@app.post("/api/search")
async def search(s: Search):
    check_city(s.state, s.city)
    if not s.custom.strip() and s.industry not in INDUSTRIES:
        raise HTTPException(400, "Choose an industry or type your own")
    if s.replaces in JOBS:
        JOBS[s.replaces]["task"].cancel()
    if sum(not j["task"].done() for k, j in JOBS.items() if k != s.replaces) >= MAX_RUNNING + MAX_WAITING:
        raise HTTPException(429, "Too many searches are running. Please try again in a few minutes.")
    for k in [k for k, j in JOBS.items() if j["task"].done()][:-9]:
        del JOBS[k]
    jid = uuid.uuid4().hex
    job = JOBS[jid] = {"status": "waiting", "rows": [], "changed": [], "start": time.time(), "error": None, "took": None,
                       "found_in": None, "label": places.slug(s.area or s.city, s.custom or s.industry)}
    job["task"] = asyncio.create_task(run(job, s, app.state.enricher))
    return {"id": jid}


def get_job(jid):
    if jid not in JOBS:
        raise HTTPException(404, "Search expired, please run it again")
    return JOBS[jid]


@app.get("/api/search/{jid}")
def progress(jid: str, since: int = -1):
    """since=-1 returns every row; afterwards only rows changed since that position."""
    j = get_job(jid)
    n = len(j["changed"])
    idx = range(len(j["rows"])) if since < 0 else j["changed"][since:n]
    return {"status": j["status"], "error": j["error"], "total": len(j["rows"]), "done": n, "took": j["took"], "found_in": j["found_in"],
            "rows": [{"i": i, **j["rows"][i]} for i in idx]}


@app.get("/api/search/{jid}/export")
def export(jid: str):
    j = get_job(jid)
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append(["Company", "Contact person", "Role", "Phone", "Phone type", "Phone seen on website", "Shared phone", "Email", "Email domain valid",
               "Website", "Website status", "Address", "Map", "Latitude", "Longitude", "Products", "Also listed as", "Other locations",
               "Related companies", "Listings merged", "Category", "Data confidence %", "Email source", "Contact source", "Company ID"])
    for r in j["rows"]:
        info = r.get("phone_info") or {}
        per = lambda f: ", ".join(f(info.get(p, {})) for p in r["phones"])
        ws.append([r["name"], r["contact"], r["contact_role"], ", ".join(r["phones"]), per(lambda i: i.get("type", "")),
                   per(lambda i: "Yes" if i.get("on_site") else "No"), per(lambda i: "Yes" if i.get("shared") else "No"),
                   ", ".join(r["emails"]), "Yes" if r["email_ok"] else "", r["website"], r["site_status"], r["address"], r["map"],
                   r["lat"], r["lon"], "; ".join(r["products"]), "; ".join(r["also_known_as"]),
                   "; ".join(l["address"] for l in r["locations"]), "; ".join(r["related"]), r["listings"], r["category"],
                   r["confidence"], r["email_source"], r["contact_source"], r["key"]])
        for cell in ws[ws.max_row]:
            if cell.data_type == "f":  # text from the web must never run as a formula
                cell.data_type = "s"
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJKLM", (34, 22, 18, 32, 18, 14, 12, 36, 12, 32, 14, 50, 30)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes, ws.auto_filter.ref = "B2", ws.dimensions
    b = io.BytesIO()
    wb.save(b)
    return Response(b.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="leads-{j["label"]}.xlsx"'})
