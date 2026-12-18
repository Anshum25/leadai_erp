"""Clean listing names, merge duplicate listings and link related companies.

Merge  = the same business listed more than once (typo, branch, product-stuffed name).
Link   = different firms that share a contact (sister firms, same owner).
A phone, website or email used by many differently named listings (a chain or agent)
is treated as shared and never used for matching.
"""
import re
import unicodedata
from difflib import SequenceMatcher

import phonenumbers

SPLIT = re.compile(r"\s+[-–—|:]+\s+|\s*\|+\s*|\s*\((.*?)\)\s*$")
GENERIC = set("""pvt private ltd limited llp the co company corporation corp p india indian international intl
industries industry enterprise enterprises and of group mfg manufacturer manufacturers manufacturing
ahmedabad gujarat rajkot surat vadodara pune mumbai delhi bangalore bengaluru chennai kolkata hyderabad
shree shri sri new""".split())
OFFICE = re.compile(r"\b(head office|office|branch|unit|plant|factory|works|godown|warehouse|showroom|registered)\b", re.I)
SHARED_AT = 4  # this many differently named listings on one contact = chain or agent


def clean_name(raw):
    """'Plastene India Ltd - FIBC Bags | Champalal' -> ('Plastene India Ltd', ['FIBC Bags', 'Champalal'], other-script name, label)"""
    raw = re.sub(r"[☀-➿\U0001F000-\U0001FAFF‍️]", " ", raw)  # emoji
    latin = "".join(ch if ord(ch) < 0x250 else " " for ch in raw)
    other = re.sub(r"\s+", " ", "".join(ch for ch in raw if ord(ch) >= 0x250 and unicodedata.category(ch)[0] in "LM" or ch == " ")).strip()
    parts = [p.strip(" ,.-") for p in SPLIT.split(latin) if p and p.strip(" ,.-")]
    main = parts[0] if parts and re.search(r"[A-Za-z]{2}", parts[0]) else latin.strip()
    tails = parts[1:]
    label = next((t for t in tails if OFFICE.search(t) and len(t) < 40), None)
    products = [t for t in tails if t != label]
    return re.sub(r"\s+", " ", main).strip(), products, other or None, label


def tokens(name):
    n = re.sub(r"&", " and ", name.lower())
    n = re.sub(r"\b([a-z])\.\s*(?=[a-z]\b)", r"\1", n)          # "N. A. Roto" -> "na roto"
    return [t for t in re.findall(r"[a-z0-9]+", n) if t not in GENERIC]


def similar(a, b, contact=False):
    """contact=True when the two listings already share a phone, website or email,
    so a looser name match is enough ("Naroto" vs "N. A. Roto Machines")."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    ja, jb = "".join(ta), "".join(tb)
    if ja == jb:
        return True
    short, long_ = sorted((ja, jb), key=len)
    if len(short) >= (5 if contact else 6) and long_.startswith(short) and (contact or len(short) >= 0.5 * len(long_)):
        return True
    if SequenceMatcher(None, ja, jb).ratio() >= (0.8 if contact else 0.9):  # spelling slips
        return True
    sa, sb = set(ta), set(tb)
    return len(sa & sb) / len(sa | sb) >= (0.5 if contact else 0.6)


def phone_type(p):
    try:
        t = phonenumbers.number_type(phonenumbers.parse(p, "IN"))
    except phonenumbers.NumberParseException:
        return "Unknown"
    return {phonenumbers.PhoneNumberType.MOBILE: "Mobile", phonenumbers.PhoneNumberType.FIXED_LINE: "Landline",
            phonenumbers.PhoneNumberType.TOLL_FREE: "Toll-free",
            phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "Mobile or landline"}.get(t, "Other")


def digits(p):
    return re.sub(r"\D", "", p)[-10:]


def merge(items, km, city_phone_names):
    """items: listing dicts from places.find_companies. Returns one dict per company."""
    from .places import FREEMAIL, host_of

    def keys(o):
        k = [("phone", digits(p)) for p in o["phones"]]
        if o["website"] and not o["website_guessed"]:
            k.append(("web", host_of(o["website"])))
        for e in o["emails"]:
            d = e.split("@")[1]
            k.append(("mail", e) if d in FREEMAIL else ("web", d))
        return k

    index = {}
    for i, o in enumerate(items):
        for k in set(keys(o)):
            index.setdefault(k, []).append(i)

    def shared(k, members):
        names = {"".join(tokens(items[i]["name"])) for i in members}
        if k[0] == "phone":
            names |= city_phone_names.get(k[1], set())
        return len(names) >= SHARED_AT

    parent = list(range(len(items)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    links = set()
    for k, members in index.items():
        if len(members) < 2:
            continue
        if shared(k, members):
            for i in members:
                items[i]["shared"].add(k)
            continue
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                a, b = members[x], members[y]
                if similar(items[a]["name"], items[b]["name"], contact=True):
                    parent[root(a)] = root(b)
                else:
                    links.add((a, b))
    # Same name within 500 m and no contact details in common: still the same place.
    by_name = {}
    for i, o in enumerate(items):
        by_name.setdefault("".join(tokens(o["name"])), []).append(i)
    for members in by_name.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                a, b = items[members[x]], items[members[y]]
                if a["name"] and km(a["lat"], a["lon"], b["lat"], b["lon"]) < 0.5:
                    parent[root(members[x])] = root(members[y])

    groups = {}
    for i in range(len(items)):
        groups.setdefault(root(i), []).append(i)
    out, where = [], {}
    for members in groups.values():
        # The best listing leads: has a real website, then most details, then data confidence.
        members.sort(key=lambda i: (not (items[i]["website"] and not items[i]["website_guessed"]),
                                    -(len(items[i]["phones"]) + len(items[i]["emails"])), -items[i]["confidence"]))
        c = dict(items[members[0]])
        c["also_known_as"], c["products"], c["locations"] = [], list(c["products"]), []
        c["sources"] = list(c.get("sources", []))
        c["listings"] = len(members)
        seen_by = {}
        for i in members:
            o = items[i]
            for p in o["phones"]:
                seen_by[p] = seen_by.get(p, 0) + 1
            if i == members[0]:
                continue
            if o["name"].lower() != c["name"].lower() and o["name"] not in c["also_known_as"]:
                c["also_known_as"].append(o["name"])
            c["phones"] += [p for p in o["phones"] if p not in c["phones"]]
            c["emails"] += [e for e in o["emails"] if e not in c["emails"]]
            c["products"] += [p for p in o["products"] if p not in c["products"]]
            c["sources"] += [x for x in o.get("sources", []) if x not in c["sources"]]
            if (o.get("listing_updated") or "") > (c.get("listing_updated") or ""):
                c["listing_updated"] = o["listing_updated"]
            c["shared"] |= o["shared"]
            if not c["website"]:
                c["website"], c["website_guessed"], c["site_status"] = o["website"], o["website_guessed"], o["site_status"]
            c["other_script_name"] = c["other_script_name"] or o["other_script_name"]
            if all(km(o["lat"], o["lon"], l["lat"], l["lon"]) > 0.5 for l in [c] + c["locations"]):
                c["locations"].append({"address": o["address"], "label": o["label"], "lat": o["lat"], "lon": o["lon"], "map": o["map"]})
        c["phone_info"] = {p: {"type": phone_type(p), "listings": seen_by.get(p, 0), "on_site": False,
                               "shared": ("phone", digits(p)) in c["shared"]} for p in c["phones"]}
        c["email_source"] = c["email_source"] if c["emails"] else None
        if c["site_status"] == "none" and c["website"]:
            c["site_status"] = "pending"
        web = next((k[1] for k in keys(c) if k[0] == "web" and k not in c["shared"]), None)
        c["key"] = f"web:{web}" if web else f"phone:{digits(c['phones'][0])}" if c["phones"] else f"id:{c['id']}"
        c["related"] = []
        del c["shared"]
        for i in members:
            where[i] = len(out)
        out.append(c)
    # Sister firms can share one website, so the ID adds the name when needed.
    count = {}
    for c in out:
        count[c["key"]] = count.get(c["key"], 0) + 1
    for c in out:
        if count[c["key"]] > 1:
            c["key"] += "/" + "-".join(tokens(c["name"]))[:40]
    for a, b in links:
        ca, cb = out[where[a]], out[where[b]]
        if ca is not cb:
            if cb["name"] not in ca["related"]:
                ca["related"].append(cb["name"])
            if ca["name"] not in cb["related"]:
                cb["related"].append(ca["name"])
    return out
