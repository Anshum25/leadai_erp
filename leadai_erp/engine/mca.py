"""Official company register (Ministry of Corporate Affairs) from data.gov.in.

Free, refreshed monthly by the government, needs a free data.gov.in API key. Covers Private and
Public Limited companies, OPCs and LLP-style registrations; not proprietorships or partnership firms.
Each state is downloaded once a month into a local file and matched to companies by name.
"""
import json, os, re, time
from pathlib import Path

import duckdb, httpx

from .dedupe import tokens
from .places import DATA, slug, _duck

RESOURCE = "https://api.data.gov.in/resource/4dbe5667-7b6b-41d7-82af-211562424d9a"
FOLDER = DATA / "mca"
FOLDER.mkdir(parents=True, exist_ok=True)
MAX_AGE = 30 * 86400
PAGE = 1000
CLOSED = re.compile(r"strike|struck|dissolv|liquidat|amalgamat|converted|vanish|closed", re.I)
STATE_CODES = {"Delhi": "delhi", "Jammu and Kashmir": "jammu and kashmir", "Dadra and Nagar Haveli and Daman and Diu": "dadra & nagar haveli"}
COLUMNS = {"CIN": "cin", "CompanyName": "name", "CompanyStatus": "status", "CompanyClass": "class",
           "CompanyCategory": "category", "CompanyRegistrationdate_date": "registered", "AuthorizedCapital": "authorised_capital",
           "PaidupCapital": "paid_capital", "Registered_Office_Address": "address", "nic_code": "nic",
           "CompanyIndustrialClassification": "industry", "CompanyROCcode": "roc"}


def state_file(state):
    return FOLDER / f"{slug(state)}.parquet"


def info(state):
    """{"rows", "updated" (government's date), "at" (our download time)} or None."""
    meta = state_file(state).with_suffix(".json")
    return json.loads(meta.read_text("utf-8")) if meta.exists() and state_file(state).exists() else None


def is_current(state):
    i = info(state)
    return bool(i) and time.time() - i["at"] < MAX_AGE


class KeyError_(Exception):
    """The API key is missing or was refused."""


def _get(h, key, state, offset, limit):
    params = {"api-key": key, "format": "json", "limit": limit, "offset": offset,
              "filters[CompanyStateCode]": STATE_CODES.get(state, state.lower())}
    for attempt in range(8):
        try:
            r = h.get(RESOURCE, params=params)
            d = r.json()
        except (httpx.HTTPError, ValueError):
            time.sleep(5 * (attempt + 1))
            continue
        err = str(d.get("error") or "") if isinstance(d, dict) else "bad answer"
        if r.status_code in (401, 403) or "key" in err.lower() and "rate" not in err.lower():
            raise KeyError_("The data.gov.in API key was refused. Check it in LeadAI Settings.")
        if err:
            time.sleep(min(60, 5 * (attempt + 1)))  # rate limited or busy
            continue
        return d
    raise RuntimeError("data.gov.in did not answer after several tries")


def download(state, key, progress=None):
    """Download every company registered in the state. Takes a few minutes for a big state."""
    if not key:
        raise KeyError_("Add a free data.gov.in API key in LeadAI Settings to use the company register.")
    f = state_file(state)
    tmp = f.with_suffix(".ndjson.tmp")
    with httpx.Client(timeout=90, headers={"User-Agent": "LeadAI-ERPNext/0.1"}) as h, tmp.open("w", encoding="utf-8") as out:
        first = _get(h, key, state, 0, PAGE)
        total, updated = int(first.get("total") or 0), first.get("updated_date")
        if not total:
            raise RuntimeError(f"The register has no companies for {state}")
        page, offset, done = first, 0, 0
        while True:
            recs = page.get("records") or []
            for r in recs:
                out.write(json.dumps({v: (r.get(k) or "").strip() for k, v in COLUMNS.items()}, ensure_ascii=False) + "\n")
            done += len(recs)
            if progress:
                progress(done, total)
            if not recs or done >= total:
                break
            offset += len(recs)
            page = _get(h, key, state, offset, PAGE)
    c = _duck()
    c.execute(f"""COPY (SELECT * FROM read_json('{tmp.as_posix()}', format='newline_delimited',
                  columns={{{", ".join(f"'{v}': 'VARCHAR'" for v in COLUMNS.values())}}}))
                  TO '{f.with_suffix(".tmp").as_posix()}' (FORMAT parquet)""")
    c.close()
    f.with_suffix(".tmp").replace(f)
    tmp.unlink(missing_ok=True)
    f.with_suffix(".json").write_text(json.dumps({"rows": done, "updated": updated, "at": time.time()}), "utf-8")
    ensure_index(state)
    return done


def key_of(name):
    return "".join(tokens(name or ""))


def number(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v >= 1e7:
        return f"₹{v / 1e7:,.2f} Cr".replace(".00 ", " ")
    if v >= 1e5:
        return f"₹{v / 1e5:,.2f} lakh".replace(".00 ", " ")
    return f"₹{v:,.0f}"


def closed(status):
    return bool(status) and bool(CLOSED.search(status))


def _record(r):
    r = {k: v if v is None or k == "registered" else str(v) for k, v in r.items()}
    return {"cin": r["cin"], "name": r["name"].title(), "status": r["status"], "class": r["class"],
            "registered": str(r["registered"] or "")[:10] or None, "paid_capital": money(r["paid_capital"]),
            "authorised_capital": money(r["authorised_capital"]), "industry": r["industry"], "address": r["address"],
            "nic": None if r["nic"] in ("", "NA") else r["nic"],
            "paid_value": number(r["paid_capital"]), "active": not closed(r["status"])}


def area_words(area_name):
    return [w for w in re.findall(r"[a-z]{3,}", (area_name or "").lower()) if w not in {"the", "phase", "estate", "industrial", "area", "park"}]


def match(items, state, city, area=None, name_rx=None, extra_limit=400):
    """Attach the register entry to each company found on the map, by name.

    Returns registered companies of this industry in the city (or area) that the map does not have,
    when name_rx (the industry's name words) is given."""
    f = state_file(state)
    if not f.exists():
        return []
    c = _duck()
    cur = c.execute("SELECT * FROM read_parquet(?)", [f.as_posix()])
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    c.close()
    city_l = city.lower()
    by_key = {}
    for r in rows:
        k = key_of(r["name"])
        if len(k) >= 4:
            by_key.setdefault(k, []).append(r)

    def pick(cands, key):
        local = [r for r in cands if city_l in (r["address"] or "").lower()]
        pool = local or cands
        live = [r for r in pool if not closed(r["status"])] or pool
        if len(live) == 1 and (local or len(key) >= 8):  # a short name elsewhere in the state is too uncertain
            return live[0]
        return None

    used = set()
    for it in items:
        for name in [it["name"], *it.get("also_known_as", [])]:
            key = key_of(name)
            hit = pick(by_key.get(key, []), key) if len(key) >= 4 else None
            if hit:
                it["mca"] = _record(hit)
                used.add(hit["cin"])
                break

    if not name_rx:
        return []
    want = area_words(area["name"]) if area else []
    rx = re.compile(name_rx)
    extra = []
    for r in rows:
        if r["cin"] in used or closed(r["status"]):
            continue
        addr = (r["address"] or "").lower()
        if city_l not in addr or (want and not all(w in addr for w in want)):
            continue
        if not rx.search(r["name"].lower()):
            continue
        extra.append(_record(r))
    extra.sort(key=lambda x: x["registered"] or "", reverse=True)
    return extra[:extra_limit]


# ---------- fast lookup for the Finder ----------
# The register for a big state has lakhs of companies. Matching names needs dedupe.tokens(), which only exists
# in Python, so the name key is worked out once per download into a small index file; a lookup then reads only
# the rows whose key is asked for.

def index_file(state):
    return FOLDER / f"{slug(state)}.idx.parquet"


def ensure_index(state):
    """Write <state>.idx.parquet: the register plus each company's name key. Rebuilt when the register is newer."""
    f, idx = state_file(state), index_file(state)
    if not f.exists():
        return None
    if idx.exists() and idx.stat().st_mtime >= f.stat().st_mtime:
        return idx
    tmp = idx.with_suffix(f".{os.getpid()}.ndjson")
    out = idx.with_suffix(f".{os.getpid()}.tmp")
    c = _duck()
    try:
        cur = c.execute("SELECT * FROM read_parquet(?)", [f.as_posix()])
        cols = [d[0] for d in cur.description]
        with tmp.open("w", encoding="utf-8") as w:
            while batch := cur.fetchmany(20000):
                for r in batch:
                    d = dict(zip(cols, r))
                    key = key_of(d["name"])
                    if len(key) >= 4:
                        d["key"] = key
                        w.write(json.dumps({k: None if v is None else str(v) for k, v in d.items()}, ensure_ascii=False) + "\n")
        c.execute(f"""COPY (SELECT * FROM read_json('{tmp.as_posix()}', format='newline_delimited',
                      columns={{{", ".join(f"'{v}': 'VARCHAR'" for v in [*cols, "key"])}}}) ORDER BY key)
                      TO '{out.as_posix()}' (FORMAT parquet)""")
        out.replace(idx)
    finally:
        c.close()
        tmp.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
    return idx


def lookup(items, state, city):
    """Attach the register entry (it["mca"]) to each company, by name, like match() but fast.

    Returns the number of companies matched, or None when this state's register is not downloaded."""
    idx = ensure_index(state)
    if not idx:
        return None
    wanted = {}
    for it in items:
        for name in [it["name"], *(it.get("also_known_as") or [])]:
            key = key_of(name)
            if len(key) >= 4:
                wanted.setdefault(key, None)
    if not wanted:
        return 0
    c = _duck()
    try:
        cur = c.execute("SELECT * FROM read_parquet(?) WHERE key IN (SELECT unnest(?::VARCHAR[]))", [idx.as_posix(), list(wanted)])
        cols = [d[0] for d in cur.description]
        by_key = {}
        for r in cur.fetchall():
            d = dict(zip(cols, r))
            by_key.setdefault(d.pop("key"), []).append(d)
    finally:
        c.close()
    city_l = city.lower()

    def pick(cands, key):  # same rules as match()
        local = [r for r in cands if city_l in (r["address"] or "").lower()]
        pool = local or cands
        live = [r for r in pool if not closed(r["status"])] or pool
        if len(live) == 1 and (local or len(key) >= 8):
            return live[0]
        return None

    n = 0
    for it in items:
        for name in [it["name"], *(it.get("also_known_as") or [])]:
            key = key_of(name)
            hit = pick(by_key.get(key, []), key) if len(key) >= 4 else None
            if hit:
                it["mca"] = _record(hit)
                n += 1
                break
    return n
