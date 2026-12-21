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
CITY_MAX_AGE = 45 * 86400  # used only when the release list cannot be read
RELEASE_CHECK = 86400  # look for a new Overture release at most once a day
_download_lock = threading.Lock()


def _duck():
    """DuckDB connection that works even when HOME is unset (supervisor/systemd workers)."""
    import pwd

    home = os.environ.get("HOME") or pwd.getpwuid(os.getuid()).pw_dir or DATA.as_posix()
    c = duckdb.connect()
    c.execute(f"SET home_directory='{home}'")
    return c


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


ESTATE_WORDS = re.compile(r"gidc|midc|sidco|riico|kiadb|apiic|tsiic|hsiidc|upsidc|industrial|estate|udyog|ind\.? area|\bsez\b|industries park|ind(ustrial)? park|phase", re.I)


def inside(lat, lon, poly):
    """Point in polygon (ray casting); poly is [[lat, lon], ...]."""
    hit, j = False, len(poly) - 1
    for i in range(len(poly)):
        (yi, xi), (yj, xj) = poly[i], poly[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def sq_km(poly):
    """Area of a small polygon given as [[lat, lon], ...] (shoelace on a local flat projection)."""
    lat0 = math.radians(sum(p[0] for p in poly) / len(poly))
    xy = [(math.radians(lon) * math.cos(lat0) * 6371, math.radians(lat) * 6371) for lat, lon in poly]
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]))) / 2


def in_area(r, area, radius):
    """Is this company in the chosen area? Estates use their mapped boundary (plus 150 m for road-side pins)."""
    if re.search(r"\b" + re.escape(area["name"].lower()) + r"\b", (r["address"] or "").lower()):
        return True
    if area.get("poly"):
        return inside(r["lat"], r["lon"], area["poly"]) or min(km(r["lat"], r["lon"], a, b) for a, b in area["poly"]) < 0.15
    return km(r["lat"], r["lon"], area["lat"], area["lon"]) <= radius


async def list_areas(state, city):
    """Localities and industrial estates in the city. Estates keep their boundary."""
    f = CACHE / f"{slug(state, city)}.areas2.json"
    if f.exists():
        return json.loads(f.read_text("utf-8"))
    g = await locate_city(state, city)
    box = f"{g['s']},{g['w']},{g['n']},{g['e']}"
    q = (f'[out:json][timeout:50];(node["place"~"^(suburb|neighbourhood|quarter|town|village)$"]["name"]({box});'
         f'way["landuse"="industrial"]["name"]({box});relation["landuse"="industrial"]["name"]({box}););out center tags geom;')
    elements = None
    main = "https://overpass-api.de/api/interpreter"
    mirrors = ["https://overpass.private.coffee/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
    async with httpx.AsyncClient(headers=UA, timeout=90) as h:
        for attempt, url in enumerate([main, mirrors[0], main, mirrors[1], main]):
            try:
                r = await h.post(url, data={"data": q})
                r.raise_for_status()
                elements = r.json()["elements"]  # when busy it can answer 200 with an HTML page
                break
            except (httpx.HTTPError, ValueError, KeyError):
                await asyncio.sleep(4 * (attempt + 1))  # the free servers ask callers to back off when busy
    if elements is None:
        raise RuntimeError("The free area list service is busy")
    areas = {}
    for e in elements:
        t = e["tags"]
        name = (t.get("name:en") or t["name"]).strip()
        c = e.get("center") or (e if "lat" in e else None)
        if not c and e.get("bounds"):  # "out geom" gives bounds instead of a centre
            b = e["bounds"]
            c = {"lat": (b["minlat"] + b["maxlat"]) / 2, "lon": (b["minlon"] + b["maxlon"]) / 2}
        if not c and e.get("geometry"):
            pts = [p for p in e["geometry"] if p]
            c = {"lat": sum(p["lat"] for p in pts) / len(pts), "lon": sum(p["lon"] for p in pts) / len(pts)}
        if not c or not re.search(r"[A-Za-z]{3}", name):
            continue
        a = {"name": name, "label": name, "lat": c["lat"], "lon": c["lon"]}
        if t.get("landuse") == "industrial":
            poly = None
            if e["type"] == "way" and len(e.get("geometry") or []) >= 3:
                pts = e["geometry"][::max(1, len(e["geometry"]) // 200)]  # keep the file small
                poly = [[round(p["lat"], 6), round(p["lon"], 6)] for p in pts]
            named = bool(ESTATE_WORDS.search(name))
            # Depots, godowns and single factories are also mapped as "industrial": keep named estates and big areas.
            if not named and (not poly or sq_km(poly) < 0.25):
                continue
            a["label"], a["estate"] = (name if named else f"{name} (industrial area)"), True
            if poly:
                a["poly"] = poly
        old = areas.get(name.lower())
        if not old or (a.get("poly") and not old.get("poly")):
            areas[name.lower()] = a
    out = sorted(areas.values(), key=lambda a: (not a.get("estate"), a["label"]))
    f.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


_release = {"at": 0, "name": None}


def _latest_release():
    """Newest Overture release (a new one comes out every month), looked up at most once a day."""
    if time.time() - _release["at"] > RELEASE_CHECK:
        x = httpx.get(BUCKET + "/?list-type=2&prefix=release/&delimiter=/", timeout=30).text
        _release.update(at=time.time(), name=max(re.findall(r"release/(\d{4}-\d\d-\d\d\.\d+)/", x)))
    return _release["name"]


def _current(f):
    """Is this city file from the newest release? Falls back to its age if the release list is unreachable."""
    if not f.exists():
        return False
    meta = f.with_suffix(".release")
    try:
        return meta.exists() and meta.read_text().strip() == _latest_release()
    except (httpx.HTTPError, ValueError):
        return time.time() - f.stat().st_mtime < CITY_MAX_AGE


def city_release(state, city):
    f = (CACHE / f"{slug(state, city)}.parquet").with_suffix(".release")
    return f.read_text().strip() if f.exists() else None


def city_file(state, city, g):
    """Download every place in the city once, then reuse the local copy."""
    f = CACHE / f"{slug(state, city)}.parquet"
    with _download_lock:
        if _current(f):
            return f
        tmp = f.with_suffix(f".{os.getpid()}.tmp")  # several workers may download at once
        try:
            release = _latest_release()
            c = _duck()
            c.execute("SET memory_limit='1GB'; SET threads=4; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
            c.execute(f"""COPY (
                SELECT id, names.primary AS name, confidence, phones, websites, emails, socials, operating_status,
                       [struct_pack(d := s.dataset, t := s.update_time) FOR s IN sources IF s.dataset <> 'Overture'] AS src,
                       taxonomy.primary AS category, taxonomy.hierarchy[1] AS grp, addresses[1].freeform AS address,
                       addresses[1].locality AS locality, addresses[1].postcode AS postcode,
                       bbox.ymin AS lat, bbox.xmin AS lon
                FROM read_parquet('s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*')
                WHERE bbox.xmin BETWEEN {g['w']} AND {g['e']} AND bbox.ymin BETWEEN {g['s']} AND {g['n']}
                  AND names.primary IS NOT NULL
            ) TO '{tmp.as_posix()}' (FORMAT parquet)""")
            c.close()
            tmp.replace(f)
            f.with_suffix(".release").write_text(release)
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


SOURCE_NAMES = {"meta": "Facebook", "microsoft": "Bing Maps", "foursquare": "Foursquare", "alltheplaces": "AllThePlaces",
                "openstreetmap": "OpenStreetMap", "pinmeto": "PinMeTo", "krick": "Krick"}


def listing_sources(src):
    """(["Facebook", "Bing Maps"], "2019-05-31"): who lists the place, and when the listing itself last changed.

    Meta's date is only the day of its data snapshot, so it does not count as an update."""
    names, updated = [], None
    for s in src or []:
        d = (s.get("d") or "").strip()
        if not d:
            continue
        n = SOURCE_NAMES.get(d.lower(), d)
        if n not in names:
            names.append(n)
        t = (s.get("t") or "")[:10]
        if d.lower() != "meta" and re.fullmatch(r"\d{4}-\d\d-\d\d", t) and t > (updated or ""):
            updated = t
    return names, updated


def find_companies(state, city, g, industry, custom="", area=None, radius=3.0, file=None):
    f = file or city_file(state, city, g)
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
    c = _duck()
    cur = c.execute(f"""SELECT * FROM (SELECT *, {cat_sql} AS cat_hit, {name_sql} AS name_hit FROM read_parquet(?))
        WHERE (cat_hit OR name_hit) AND coalesce(operating_status,'open') NOT LIKE '%closed%'""", match_params + params)
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    c.close()

    # Phones used by many differently named listings anywhere in the city (agents, chains).
    c = _duck()
    city_phone_names = {}
    for ph, n in c.execute("""SELECT right(regexp_replace(p, '\\D', '', 'g'), 10) d, list(DISTINCT lower(name)) FROM read_parquet(?), unnest(phones) t(p)
                              GROUP BY 1 HAVING count(DISTINCT lower(name)) >= 2""", [f.as_posix()]).fetchall():
        city_phone_names[ph] = {"".join(tokens(x)) for x in n}
    c.close()

    items = []
    rows.sort(key=lambda r: (-(r["cat_hit"] + r["name_hit"]), -(r["confidence"] or 0)))
    for r in rows:
        if area and not in_area(r, area, radius):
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
        sources, updated = listing_sources(r.get("src"))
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
             "site_status": "pending" if site else "none", "shared": set(),
             "sources": sources, "listing_updated": updated})
    return merge(items, km, city_phone_names)
