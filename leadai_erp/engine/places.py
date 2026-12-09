"""Free company data: Overture Maps (companies) + OpenStreetMap (locations).

Import this only inside a request or background job, after Frappe has picked the site:
the data folder is per site (sites/<site>/private/leadai).
"""
import asyncio, json, math, os, re, threading, time
from pathlib import Path
from urllib.parse import urlparse

import duckdb, httpx, phonenumbers

from .dedupe import clean_name, merge, tokens
from .industries import BLOCK, CONSUMER, INDUSTRIES, NOT_B2B

def _site_folder():
    try:
        import frappe

        if getattr(frappe.local, "site", None):
            return frappe.get_site_path("private", "leadai")
    except ImportError:
        pass
    return Path(__file__).parent / "data"


DATA = Path(os.environ.get("LEADAI_DATA") or _site_folder()).resolve()
CACHE = DATA / "cities"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "LeadAI-ERPNext/0.1"}
BUCKET = "https://overturemaps-us-west-2.s3.amazonaws.com"
CITY_MAX_AGE = 45 * 86400
_download_lock = threading.Lock()
_geo_lock = asyncio.Lock()

FREEMAIL = {"gmail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "hotmail.com", "outlook.com", "rediffmail.com",
            "live.com", "icloud.com", "ymail.com", "aol.com", "msn.com", "protonmail.com", "zoho.com", "googlemail.com"}
# Profile/directory/locator pages: not the company's own website.
NOT_OWN_SITE = {"instagram.com", "facebook.com", "fb.com", "youtube.com", "youtu.be", "linkedin.com", "twitter.com", "x.com",
                "wa.me", "whatsapp.com", "indiamart.com", "justdial.com", "jsdl.in", "tradeindia.com", "exportersindia.com",
                "google.com", "goo.gl", "g.page", "linktr.ee", "bit.ly", "zomato.com", "swiggy.com", "oyorooms.com",
                "t.me", "pinterest.com", "amazon.in", "flipkart.com", "sulekha.com", "g.co", "maps.app.goo.gl"}


def slug(*parts):
    return re.sub(r"[^a-z0-9]+", "-", " ".join(parts).lower()).strip("-")


def km(a, b, c, d):
    x = math.radians(d - b) * math.cos(math.radians((a + c) / 2))
    return 6371 * math.hypot(x, math.radians(c - a))


async def locate_city(state, city):
    """City centre and search box, cached on disk."""
    f = CACHE / f"{slug(state, city)}.geo.json"
    if f.exists():
        return json.loads(f.read_text("utf-8"))
    async with _geo_lock, httpx.AsyncClient(headers=UA, timeout=30) as h:
        r = await h.get("https://nominatim.openstreetmap.org/search", params={
            "city": city, "state": state, "country": "India", "format": "json", "limit": 1})
        r.raise_for_status()
        hits = r.json()
        await asyncio.sleep(1)  # Nominatim allows one request per second
        if not hits:
            r = await h.get("https://nominatim.openstreetmap.org/search", params={
                "q": f"{city}, {state}, India", "format": "json", "limit": 1})
            r.raise_for_status()
            hits = r.json()
            await asyncio.sleep(1)
    if not hits:
        raise ValueError(f"Could not find {city}, {state} on the map")
    p = hits[0]
    lat, lon = float(p["lat"]), float(p["lon"])
    s, n, w, e = map(float, p["boundingbox"])
    # Boundaries range from a single point to a whole district: keep 8-25 km each way.
    ky, kx = 1 / 111.0, 1 / (111.0 * math.cos(math.radians(lat)))
    half = lambda span, k: min(max(span, 8 * k), 25 * k)
    geo = {"lat": lat, "lon": lon, "s": lat - half(lat - s, ky), "n": lat + half(n - lat, ky),
           "w": lon - half(lon - w, kx), "e": lon + half(e - lon, kx)}
    f.write_text(json.dumps(geo), "utf-8")
    return geo


async def list_areas(state, city):
    f = CACHE / f"{slug(state, city)}.areas.json"
    if f.exists():
        return json.loads(f.read_text("utf-8"))
    g = await locate_city(state, city)
    box = f"{g['s']},{g['w']},{g['n']},{g['e']}"
    q = (f'[out:json][timeout:50];(node["place"~"^(suburb|neighbourhood|quarter|town|village)$"]["name"]({box});'
         f'way["landuse"="industrial"]["name"]({box}););out center tags;')
    elements = None
    main, mirror = "https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"
    async with httpx.AsyncClient(headers=UA, timeout=60) as h:
        for url in (main, main, mirror):
            try:
                r = await h.post(url, data={"data": q})
                r.raise_for_status()
                elements = r.json()["elements"]  # when busy it can answer 200 with an HTML page
                break
            except (httpx.HTTPError, ValueError, KeyError):
                await asyncio.sleep(3)
    if elements is None:
        raise RuntimeError("The free area list service is busy")
    areas = {}
    for e in elements:
        t = e["tags"]
        name = (t.get("name:en") or t["name"]).strip()
        c = e.get("center", e)
        if re.search(r"[A-Za-z]{3}", name) and name.lower() not in areas:
            areas[name.lower()] = {"name": name, "lat": c["lat"], "lon": c["lon"]}
    out = sorted(areas.values(), key=lambda a: a["name"])
    f.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


def _latest_release():
    x = httpx.get(BUCKET + "/?list-type=2&prefix=release/&delimiter=/", timeout=30).text
    return max(re.findall(r"release/(\d{4}-\d\d-\d\d\.\d+)/", x))


def city_file(state, city, g):
    """Download every place in the city once, then reuse the local copy."""
    f = CACHE / f"{slug(state, city)}.parquet"
    with _download_lock:
        if f.exists() and time.time() - f.stat().st_mtime < CITY_MAX_AGE:
            return f
        tmp = f.with_suffix(f".{os.getpid()}.tmp")  # several workers may download at once
        try:
            c = duckdb.connect()
            c.execute("SET memory_limit='1GB'; SET threads=4; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
            c.execute(f"""COPY (
                SELECT id, names.primary AS name, confidence, phones, websites, emails, socials, operating_status,
                       taxonomy.primary AS category, taxonomy.hierarchy[1] AS grp, addresses[1].freeform AS address,
                       addresses[1].locality AS locality, addresses[1].postcode AS postcode,
                       bbox.ymin AS lat, bbox.xmin AS lon
                FROM read_parquet('s3://overturemaps-us-west-2/release/{_latest_release()}/theme=places/type=place/*')
                WHERE bbox.xmin BETWEEN {g['w']} AND {g['e']} AND bbox.ymin BETWEEN {g['s']} AND {g['n']}
                  AND names.primary IS NOT NULL
            ) TO '{tmp.as_posix()}' (FORMAT parquet)""")
            c.close()
            tmp.replace(f)
        except Exception:
            tmp.unlink(missing_ok=True)
            if not f.exists():
                raise  # otherwise an older copy is better than nothing
    return f


def host_of(url):
    try:
        return (urlparse(url if "://" in url else "http://" + url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def own_site(url):
    h = host_of(url)
    return bool(h) and "." in h and not any(h == b or h.endswith("." + b) for b in NOT_OWN_SITE)


def fmt_phone(p):
    try:
        n = phonenumbers.parse(p, "IN")
        if phonenumbers.is_valid_number(n):
            return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    except phonenumbers.NumberParseException:
        pass
    return None


def find_companies(state, city, g, industry, custom="", area=None, radius=3.0):
    f = city_file(state, city, g)
    params, neg = [f.as_posix()], None
    if custom:
        words = [re.escape(w.strip().lower()) for w in custom.split(",") if w.strip()]
        rx = r"\b(" + "|".join(words) + ")"
        catrx = "(" + "|".join(w.replace(r"\ ", "_") for w in words) + ")"
        cat_sql, name_sql = "regexp_matches(coalesce(category,''), ?)", "regexp_matches(lower(name), ?)"
        match_params = [catrx, rx]
    else:
        cats, keys = INDUSTRIES[industry]
        if cats == ["*manufacturer"]:
            cat_sql, match_params = "coalesce(category,'') LIKE ?", ["%manufactur%"]
        else:
            cat_sql, match_params = "coalesce(list_contains(?::VARCHAR[], category), false)", [cats]
        name_sql = "regexp_matches(lower(name), ?)"
        match_params = match_params + [r"\b(" + "|".join(keys) + ")"]
        if industry not in CONSUMER:
            neg = BLOCK.get(industry, BLOCK["*"])
            name_sql = f"({name_sql} AND NOT coalesce(list_contains(?::VARCHAR[], grp), false))"
            match_params.append(NOT_B2B)
    c = duckdb.connect()
    cur = c.execute(f"""SELECT * FROM (SELECT *, {cat_sql} AS cat_hit, {name_sql} AS name_hit FROM read_parquet(?))
        WHERE (cat_hit OR name_hit) AND coalesce(operating_status,'open') NOT LIKE '%closed%'""", match_params + params)
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    c.close()

    # Phones used by many differently named listings anywhere in the city (agents, chains).
    c = duckdb.connect()
    city_phone_names = {}
    for ph, n in c.execute("""SELECT right(regexp_replace(p, '\\D', '', 'g'), 10) d, list(DISTINCT lower(name)) FROM read_parquet(?), unnest(phones) t(p)
                              GROUP BY 1 HAVING count(DISTINCT lower(name)) >= 2""", [f.as_posix()]).fetchall():
        city_phone_names[ph] = {"".join(tokens(x)) for x in n}
    c.close()

    items = []
    rows.sort(key=lambda r: (-(r["cat_hit"] + r["name_hit"]), -(r["confidence"] or 0)))
    for r in rows:
        if area:
            in_text = re.search(r"\b" + re.escape(area["name"].lower()) + r"\b", (r["address"] or "").lower())
            if not in_text and km(r["lat"], r["lon"], area["lat"], area["lon"]) > radius:
                continue
        if neg and re.search(neg, r["name"].lower()):
            continue
        phones = list(dict.fromkeys(filter(None, map(fmt_phone, r["phones"] or []))))
        sites = [w for w in r["websites"] or [] if own_site(w)]
        emails = [e.strip().lower() for e in r["emails"] or [] if re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", e.strip())]
        site, guessed = (sites[0], False) if sites else (None, False)
        if not site:  # info@acme.com usually means acme.com is the website; the crawler confirms it
            dom = next((e.split("@")[1] for e in emails if e.split("@")[1] not in FREEMAIL), None)
            if dom:
                site, guessed = "http://" + dom, True
        if site and "://" not in site:
            site = "http://" + site
        name, products, other, label = clean_name(r["name"])
        items.append({"id": r["id"], "name": name, "other_script_name": other, "products": products, "label": label,
             "category": (r["category"] or "").replace("_", " "),
             "phones": phones, "emails": emails, "website": site, "website_guessed": guessed,
             "social": (r["socials"] or [None])[0],
             "address": ", ".join(x.strip().replace("\\n", " ") for x in (r["address"], r["locality"], r["postcode"]) if x and x.strip()),
             "lat": round(r["lat"], 6), "lon": round(r["lon"], 6),
             "map": f"https://www.google.com/maps/search/?api=1&query={r['lat']:.6f},{r['lon']:.6f}",
             "confidence": round((r["confidence"] or 0) * 100), "contact": None, "contact_role": None, "contact_source": None,
             "email_source": "Overture Maps" if emails else None, "email_ok": None, "phone_ok": False,
             "site_status": "pending" if site else "none", "shared": set()})
    return merge(items, km, city_phone_names)
