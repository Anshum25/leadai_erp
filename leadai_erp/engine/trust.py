"""One trust level per company, from how many independent checks agree.

Found      one map listing, nothing else confirms it
Likely     two or more checks agree (website matches, several listings or sources, email works)
Verified   registered and Active with the government (MCA), or its phone is published on its own website
Confirmed  a salesperson's call reached the right company
Closed     the government register says struck off, dissolved, in liquidation or merged
"""
import re
import time

from .mca import closed

LEVELS = ["Closed", "Found", "Likely", "Verified", "Confirmed"]
GOOD_CALL = "Connected - right company"
BAD_CALLS = {"Wrong number", "Not reachable", "Switched off"}
OLD_YEARS = 3


def digits(p):
    return re.sub(r"\D", "", p or "")[-10:]


def assess(c, calls=None):
    """calls: {phone digits: (result, date)} from salespeople. Sets c["trust"], c["trust_reasons"], c["warnings"]."""
    calls = calls or {}
    reasons, warnings = [], []
    info = c.get("phone_info") or {}
    for p in c.get("phones", []):
        hit = calls.get(digits(p))
        if hit:
            info.setdefault(p, {})["call"] = hit[0]
    mca = c.get("mca") or {}
    good_call = next((calls[digits(p)] for p in c.get("phones", []) if calls.get(digits(p), ("",))[0] == GOOD_CALL), None)
    on_site = any(i.get("on_site") for i in info.values())

    if mca:
        if closed(mca.get("status")):
            warnings.append(f"Government register: {mca['status']}")
        else:
            reasons.append(f"Registered company, {mca.get('status') or 'status unknown'} (MCA)")
    if good_call:
        reasons.append(f"Call reached the right company ({good_call[1]})")
    if on_site:
        reasons.append("Phone published on its own website")
    if c.get("site_status") == "ok":
        reasons.append("Website opens and matches the company")
    sources = c.get("sources") or []
    if len(sources) >= 2:
        reasons.append("Listed by " + " and ".join(sources))
    elif (c.get("listings") or 1) >= 2:
        reasons.append(f"{c['listings']} map listings")
    if c.get("email_ok"):
        reasons.append("Email domain receives mail")

    phones = c.get("phones", [])
    if phones and all(info.get(p, {}).get("call") in BAD_CALLS for p in phones):
        warnings.append("Every number failed when called")
    updated = c.get("listing_updated")
    if updated and sources and "Facebook" not in sources and c.get("site_status") != "ok":
        if int(updated[:4]) <= time.gmtime().tm_year - OLD_YEARS:
            warnings.append(f"Old listing, last updated {updated[:7]}")
    if c.get("site_status") == "unreachable":
        warnings.append("Website not opening")

    if mca and closed(mca.get("status")):
        level = "Closed"
    elif good_call:
        level = "Confirmed"
    elif (mca and mca.get("status", "").lower() == "active") or on_site:
        level = "Verified"
    elif len([r for r in reasons if "MCA" not in r]) >= 2:
        level = "Likely"
    else:
        level = "Found"
    if level in ("Verified", "Likely") and "Every number failed when called" in warnings:
        level = LEVELS[LEVELS.index(level) - 1]
    c["trust"], c["trust_reasons"], c["warnings"] = level, reasons, warnings
    return level
