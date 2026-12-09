"""Visit each company's own website and pull out emails, phones and a contact person.

Fast path is a plain HTTP request; pages that need JavaScript go through Crawl4AI.
Nothing is guessed: a value is only kept if it is written on the page.
"""
import asyncio, html, ipaddress, json, os, re, socket, sqlite3, time, zlib
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import dns.asyncresolver, dns.exception, dns.resolver, httpx

from .dedupe import phone_type
from .places import DATA, FREEMAIL, fmt_phone, host_of, own_site

UA = "Mozilla/5.0 (compatible; LeadAI-ERPNext/0.1)"
SITE_MAX_AGE = 30 * 86400
MAX_BYTES = 2_000_000
EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,10}\b")
BAD_EMAIL = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js)$|example\.|domain\.com|sentry|wixpress|yourmail|youremail|test@|email@", re.I)
PHONE = re.compile(r"(?:\+?91[\s-]*)?(?:0?[6-9]\d(?:[\s-]?\d){8}|0\d{2,4}[\s-]?\d{6,8})(?!\d)")
LINK = re.compile(r"""<a\b[^>]*?href\s*=\s*["']([^"'#]+)["'][^>]*>(.*?)</a>""", re.I | re.S)
WANTED = [("contact", 0), ("reach", 1), ("about", 2), ("team", 1), ("director", 1), ("management", 1), ("leadership", 1), ("profile", 3), ("founder", 1)]

ROLE = (r"(?:Managing Director|Director|Founder(?: (?:&|and) CEO)?|Co-?Founder|Proprietor|Owner|Managing Partner|Partner|CEO|"
        r"Chief Executive Officer|Chairman|Sales Manager|Marketing Manager|Marketing Head|General Manager)")
WORD = r"[A-Z](?:[a-z]+|[A-Z]+|\.)"
NAME = rf"{WORD}(?:[ ]{WORD}|\.[ ]?{WORD}){{1,3}}"
TITLE = r"(?:Mr|Mrs|Ms|Miss|Shri|Smt|Dr|Er|CA)\b\.?[ ]*"
CONTACTS = [  # most reliable first
    (re.compile(rf"(?i:contact person|contact name|key person)(?i:\s+name)?\s*[:\-–|]*\s*(?:{TITLE})?(?P<n>{NAME})(?:\s*[(,\-–|]\s*(?P<r>{ROLE}))?"), "Contact person"),
    (re.compile(rf"{TITLE}(?P<n>{NAME})\s*[(,\-–|:]*\s*(?P<r>{ROLE})\b"), None),
    (re.compile(rf"\b(?P<r>{ROLE})\s*[:\-–|]\s*(?:{TITLE})?(?P<n>{NAME})"), None),
    (re.compile(rf"\b(?P<r>{ROLE}),?\s+{TITLE}(?P<n>{NAME})"), None),
    (re.compile(rf"(?:^|\n)(?P<n>{NAME})\s*[\n(,\-–|]\s*(?P<r>{ROLE})\s*\)?(?=\n|$)"), None),
]
NOT_NAME = set("""about address our the we us company contact home call email mail mobile phone products product services service
private limited pvt ltd llp industries industry india enterprise enterprises director directors managing message desk founder quality vision mission
team read more view all send enquiry inquiry get quote sales marketing manager office head factory works plot road estate gidc gujarat ahmedabad
welcome why choose profile certificate infrastructure gallery group corporation engineering plastic plastics machinery exports export trading
board chairman owner partner ceo experience years leadership management business name number details person website proprietor general
established nature type legal status gst turnover since under guidance from with and for of in is by to at""".split())

# Filler people left over from website templates.
PLACEHOLDER = re.compile(r"\b(john|jane|alex|david|michael|robert|sarah|emily|james|mark|adam|peter|maria|anna)\s+"
                         r"(doe|smith|johnson|williams|brown|jones|miller|davis|wilson|parker|taylor|martin|lee)\b", re.I)
TESTIMONIAL = re.compile(r"testimonial|clients? says?|customers? says?|what (our )?(clients|customers|people)|happy (clients|customers)|reviews|yours (faithfully|sincerely)|[⭐★]", re.I)

_db = sqlite3.connect(DATA / "sites.sqlite", check_same_thread=False, timeout=30)  # shared by workers
_db.execute("CREATE TABLE IF NOT EXISTS page_cache(url TEXT PRIMARY KEY, at REAL, pages BLOB)")


def slim(h):
    """Drop what we never read, so the saved copy of a page stays small."""
    h = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>|<!--.*?-->", " ", h)
    return re.sub(r"data:[a-z]+/[^\"')\s]+", "", h)


def prune():
    _db.execute("DELETE FROM page_cache WHERE at < ?", (time.time() - SITE_MAX_AGE,))
    _db.commit()


_mx = {}


def to_text(h):
    h = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", h)
    h = re.sub(r"(?i)<(br|/p|/div|/li|/h\d|/tr|/td|/section|/span|/strong|/b|/a)\b[^>]*>", "\n", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t\r\f\v\xa0]+", " ", t)
    return re.sub(r"\s*\n\s*", "\n", t).strip()


def cf_emails(h):
    """Cloudflare hides addresses as hex XORed with the first byte."""
    for x in re.findall(r'data-cfemail="([0-9a-fA-F]{6,})"', h):
        b = bytes.fromhex(x[:len(x) // 2 * 2])
        yield bytes(c ^ b[0] for c in b[1:]).decode("utf-8", "ignore")


async def public_host(host):
    """Only crawl public internet addresses, never this PC or the local network."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 80, type=socket.SOCK_STREAM)
        return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except (OSError, UnicodeError, ValueError):
        return False


class Enricher:
    def __init__(self):
        sites, browsers = int(os.environ.get("LEADAI_SITES", 20)), int(os.environ.get("LEADAI_BROWSERS", 3))
        prune()
        self.sem = asyncio.Semaphore(sites)
        self.bsem = asyncio.Semaphore(browsers)
        self.blk = asyncio.Lock()
        self.browser = None
        self.http = httpx.AsyncClient(headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=httpx.Timeout(12, connect=6),
                                      verify=False,  # many small-company sites have expired certificates; we only read public pages
                                      limits=httpx.Limits(max_connections=60))

    async def close(self):
        await self.http.aclose()
        if self.browser:
            await self.browser.close()

    async def get(self, url):
        for _ in range(6):
            if urlparse(url).scheme not in ("http", "https") or not await public_host(urlparse(url).hostname or ""):
                return None, url
            async with self.http.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html") and "text" not in r.headers.get("content-type", ""):
                    return None, url
                buf = b""
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        break
                return buf.decode(r.encoding or "utf-8", "replace"), url
        return None, url

    async def safe_get(self, url):
        try:
            return await asyncio.wait_for(self.get(url), 20)
        except (httpx.HTTPError, httpx.InvalidURL, asyncio.TimeoutError, ValueError, LookupError, KeyError):
            return None, url

    async def render(self, url):
        if os.environ.get("LEADAI_BROWSER") != "1" or not await public_host(urlparse(url).hostname or ""):
            return None
        try:
            from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
        except ImportError:  # optional extra not installed: skip JavaScript-only sites
            return None
        async with self.bsem:
            try:
                async with self.blk:
                    if not self.browser:
                        b = AsyncWebCrawler(config=BrowserConfig(headless=True, text_mode=True, verbose=False))
                        await b.start()
                        self.browser = b
                r = await asyncio.wait_for(self.browser.arun(url, config=CrawlerRunConfig(
                    cache_mode=CacheMode.BYPASS, page_timeout=15000, delay_before_return_html=1.0, verbose=False)), 30)
                return r.html if r.success else None
            except Exception as e:  # a browser failure must not stop the other companies
                print("render failed", url, type(e).__name__, str(e)[:120])
                return None

    async def pages(self, site):
        """[(url, html)] for the home page plus up to 4 contact/about pages."""
        row = _db.execute("SELECT at, pages FROM page_cache WHERE url=?", (site,)).fetchone()
        if row and time.time() - row[0] < SITE_MAX_AGE:
            return json.loads(zlib.decompress(row[1]))
        base = f"{urlparse(site).scheme}://{urlparse(site).netloc}"
        rp = RobotFileParser()
        robots, _ = await self.safe_get(base + "/robots.txt")
        rp.parse((robots or "").splitlines() if "<html" not in (robots or "").lower() else [])
        if not rp.can_fetch("LeadAI-ERPNext", site):
            return []
        h, url = await self.safe_get(site)
        if h is None and site.startswith("http://"):
            h, url = await self.safe_get("https://" + site[7:])
        js = h is not None and len(to_text(h)) < 300
        if js:
            h = await self.render(url) or h
        if not h:
            return []  # not cached, so a site that is briefly down is retried next time
        out, links = [(url, h)], {}
        for href, label in LINK.findall(h):
            try:
                u = urljoin(url, html.unescape(href.strip()))
                p = urlparse(u)
            except ValueError:
                continue
            if p.scheme not in ("http", "https") or host_of(u) != host_of(url) or re.search(r"\.(pdf|jpe?g|png|docx?|zip)$", p.path, re.I):
                continue
            hay = (p.path + " " + re.sub(r"<[^>]+>", "", label)).lower()
            rank = min((w for k, w in WANTED if k in hay), default=None)
            if rank is not None and u.rstrip("/") != url.rstrip("/") and len(p.path) < 120:
                links[u] = min(rank, links.get(u, 9))
        todo = [u for u in sorted(links, key=links.get) if rp.can_fetch("LeadAI-ERPNext", u)][:4]

        async def one(u):
            return (await self.render(u), u) if js else await self.safe_get(u)
        for (h2, u2) in await asyncio.gather(*map(one, todo)):
            if h2:
                out.append((u2, h2))
        out = [(u, slim(p)) for u, p in out]
        _db.execute("INSERT OR REPLACE INTO page_cache VALUES(?,?,?)", (site, time.time(), zlib.compress(json.dumps(out).encode())))
        _db.commit()
        return out

    async def enrich(self, c):
        async with self.sem:
            pages = []
            if c["website"] and own_site(c["website"]):
                try:
                    pages = await asyncio.wait_for(self.pages(c["website"]), 75)
                except asyncio.TimeoutError:
                    pass  # counted as not opening
            if c["website"]:
                apply_pages(c, pages)
            await check_emails(c)
        return c


def belongs(c, text, digits):
    """Is this really the company's site (not parked, resold or somebody else's)?"""
    if any(re.sub(r"\D", "", p)[-10:] in digits for p in c["phones"]):
        return True
    low = text.lower()
    if any(e in low for e in c["emails"]):
        return True
    generic = NOT_NAME | {"shree", "shri", "shre", "new", "sri", "company", "solutions", "technologies", "international"}
    words = [w for w in re.findall(r"[a-z0-9]{3,}", c["name"].lower()) if w not in generic]
    return bool(words) and re.search(r"\b" + re.escape(words[0]), low) is not None


def find_contact(text, company):
    comp = re.sub(r"[^a-z]", "", company.lower())
    for rx, default in CONTACTS:
        for m in rx.finditer(text):
            n = re.sub(r"\s+", " ", m["n"]).strip(" .")
            w = re.findall(r"[a-z]+", n.lower())
            while w and w[-1] in NOT_NAME:  # "Rajesh Patel Mobile" -> "Rajesh Patel"
                w.pop()
                n = n.rsplit(" ", 1)[0]
            if len(w) < 2 or max(map(len, w)) < 3 or set(w) & NOT_NAME or "".join(w) in comp or PLACEHOLDER.search(n):
                continue
            # A name + job title under "What our clients say" is a customer, not this company.
            if default is None and TESTIMONIAL.search(text[max(0, m.start() - 1500):m.start()]):
                continue
            return (n.title() if n.isupper() else n), (m.groupdict().get("r") or default)
    return None


def apply_pages(c, pages):
    if not pages:
        c["site_status"] = "unreachable"
        if c["website_guessed"]:
            c["website"], c["site_status"] = None, "none"
        return
    texts = [(u, h, to_text(h)) for u, h in pages]
    alltext = "\n".join(t for _, _, t in texts)
    raw = " ".join(h for _, h, _ in texts)
    digits = re.sub(r"[\s\-().+]", "", alltext + " " + " ".join(re.findall(r"tel:([^\"'>]+)", raw)))
    if not belongs(c, alltext, digits):
        c["site_status"] = "mismatch"
        if c["website_guessed"]:
            c["website"], c["site_status"] = None, "none"
        return
    c["site_status"] = "ok"
    for p in c["phones"]:
        c["phone_info"][p]["on_site"] = re.sub(r"\D", "", p)[-10:] in digits
    c["phone_ok"] = any(i["on_site"] for i in c["phone_info"].values())
    site = host_of(pages[0][0])
    found = {}
    for u, h, t in texts:
        mailto = [unquote(x) for x in re.findall(r"mailto:([^\"'?>]+)", h, re.I)]
        for e in EMAIL.findall(" ".join(mailto) + " " + t) + list(cf_emails(h)):
            e = e.lower().strip(".")
            dom = e.split("@")[-1]
            # Skip third-party addresses such as the web designer's in the footer.
            if EMAIL.fullmatch(e) and not BAD_EMAIL.search(e) and (dom in FREEMAIL or dom == site or site.endswith("." + dom) or e in c["emails"]):
                found.setdefault(e, u)
    if found:
        order = sorted(found, key=lambda e: e.split("@")[1] in FREEMAIL)
        c["emails"] = order[:3] + [e for e in c["emails"] if e not in order[:3]][:1]
        c["email_source"] = found[order[0]]
    if not c["phones"]:
        c["phones"] = list(dict.fromkeys(filter(None, map(fmt_phone, PHONE.findall(alltext)))))[:2]
        c["phone_info"] = {p: {"type": phone_type(p), "listings": 0, "on_site": True, "shared": False} for p in c["phones"]}
        c["phone_ok"] = bool(c["phones"])
    for u, _, t in texts[1:] + texts[:1]:
        hit = find_contact(t, c["name"])
        if hit:
            c["contact"], c["contact_role"], c["contact_source"] = *hit, u
            break


async def has_mx(dom):
    """True/False if we know, None if the lookup itself failed."""
    if dom not in _mx:
        try:
            a = await dns.asyncresolver.resolve(dom, "MX", lifetime=6)
            _mx[dom] = any(str(r.exchange) != "." for r in a)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            _mx[dom] = False
        except (dns.exception.DNSException, UnicodeError):
            return None
    return _mx[dom]


async def check_emails(c):
    if not c["emails"]:
        return
    res = [(e, await has_mx(e.split("@")[1])) for e in c["emails"]]
    c["emails"] = [e for e, ok in res if ok is not False]
    c["email_ok"] = any(ok for _, ok in res)
    if not c["emails"]:
        c["email_source"] = None
