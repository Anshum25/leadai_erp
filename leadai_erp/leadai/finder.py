"""Instant company finder: filters the city's saved company data directly.

Nothing is queued and no LeadAI Search is created. The only wait is the first time a city
is used, while its company data is downloaded once (then reused for 45 days).
Companies are saved as LeadAI Company only when they are turned into Leads.
"""

import asyncio
import hashlib
import json
import time

import frappe
from frappe import _

from .api import as_list, check_place, company_row

MAX_INDUSTRIES = 10
CACHE_FOR = 3600


def cache_key(state, city):
	return f"leadai-city-error:{state}:{city}"


def city_paths(state, city):
	from leadai_erp.engine import places

	base = places.CACHE / places.slug(state, city)
	return base.with_name(base.name + ".parquet"), base.with_name(base.name + ".geo.json")


def prepare_city(state, city):
	"""Background job: find the city on the map and download its companies once."""
	from leadai_erp.engine import places

	try:
		g = asyncio.run(places.locate_city(state, city))
		places.city_file(state, city, g)
		frappe.cache.delete_value(cache_key(state, city))
	except Exception as e:
		frappe.log_error(title=_("LeadAI: city download failed"), message=frappe.get_traceback())
		frappe.cache.set_value(cache_key(state, city), str(e)[:300] or type(e).__name__, expires_in_sec=600)


@frappe.whitelist()
def city_status(state, city):
	"""ready: data is on this server. Otherwise the one-time download is started (once)."""
	frappe.has_permission("LeadAI Company", "read", throw=True)
	check_place(state, city)
	data, geo = city_paths(state, city)
	if data.exists() and geo.exists():
		return {"ready": True}
	error = frappe.cache.get_value(cache_key(state, city))
	if error:
		frappe.cache.delete_value(cache_key(state, city))
		return {"ready": False, "error": error}
	frappe.enqueue("leadai_erp.leadai.finder.prepare_city", queue="long", timeout=1800,
				   job_id=f"leadai-city-{state}-{city}", deduplicate=True, state=state, city=city)
	return {"ready": False}


def run_find(state, city, area=None, industries=None, keyword=None):
	from leadai_erp.engine import places
	from leadai_erp.engine.industries import INDUSTRIES

	check_place(state, city)
	data, geo_file = city_paths(state, city)
	if not (data.exists() and geo_file.exists()):
		frappe.throw(_("The company data for {0} is still being prepared. Please wait a moment.").format(city))
	industries = [i for i in as_list(industries) if i in INDUSTRIES][:MAX_INDUSTRIES]
	keyword = (keyword or "").strip()[:100]
	if not industries and not keyword:
		return []
	geo = json.loads(geo_file.read_text("utf-8"))
	place = None
	if area:
		place = next((a for a in asyncio.run(places.list_areas(state, city)) if area in (a["label"], a["name"])), None)
		if not place:
			frappe.throw(_("Area {0} was not found in {1}").format(area, city))

	rows, seen = [], set()
	for industry, custom in [(i, "") for i in industries] + ([(None, keyword)] if keyword else []):
		for r in cached_find(places, state, city, geo, industry, custom, area, place, data):
			if r["key"] not in seen:
				seen.add(r["key"])
				r["industry"] = industry or keyword
				rows.append(r)
	if rows:
		from leadai_erp.engine import mca

		try:
			mca.lookup(rows, state, city)  # government register: CIN, status, age, capital
		except Exception:
			frappe.log_error(title=_("LeadAI: register lookup failed"), message=frappe.get_traceback())
	return rows


def register_status(state):
	"""Is the government company register ready for this state? Starts the download when it is not."""
	from leadai_erp.engine import mca

	from .jobs import api_key, enqueue_register

	note = next((x for x in (frappe.db.get_single_value("LeadAI Settings", "register_states") or "").splitlines()
				 if x.startswith(state + ":")), None)
	if mca.state_file(state).exists():
		info = mca.info(state) or {}
		return {"ready": True, "rows": info.get("rows"), "updated": (info.get("updated") or "")[:10]}
	if not api_key(frappe.get_single("LeadAI Settings")):
		return {"ready": False, "no_key": True}
	if not (note and ("refused" in note or "failed" in note)):
		enqueue_register(state)
		frappe.db.commit()
	return {"ready": False, "downloading": not note, "note": note}


def cached_find(places, state, city, geo, industry, custom, area, place, data):
	"""One industry's companies, kept for an hour so ticking filters on and off is instant."""
	key = "leadai-find:" + hashlib.sha1(json.dumps([state, city, area, industry, custom.lower(), data.stat().st_mtime]).encode()).hexdigest()
	rows = frappe.cache.get_value(key)
	if rows is None:
		rows = places.find_companies(state, city, geo, industry, custom, place, file=data)
		frappe.cache.set_value(key, rows, expires_in_sec=CACHE_FOR)
	return [dict(r) for r in rows]


def mark_leads(rows):
	from .leads import LeadIndex

	index = LeadIndex()
	for r in rows:
		lead, _how = index.find(frappe._dict(company_key=r["key"], website=r.get("website"), site_status=r.get("site_status"),
											 phones="\n".join(r["phones"]), emails="\n".join(r["emails"])))
		r["lead"] = lead


@frappe.whitelist()
def find(state, city, area=None, industries=None, keyword=None):
	frappe.has_permission("LeadAI Company", "read", throw=True)
	start = time.time()
	rows = run_find(state, city, area, industries, keyword)
	mark_leads(rows)
	out = []
	for r in rows:
		row = company_row(frappe._dict(
			name=r["key"], company_key=r["key"], company_name=r["name"], other_script_name=r.get("other_script_name"),
			category=r["category"], products="\n".join(r["products"]), also_known_as="\n".join(r["also_known_as"]),
			related="\n".join(r["related"]), phones="\n".join(r["phones"]), phone_info=r.get("phone_info") or {},
			emails="\n".join(r["emails"]), website=r.get("website"), site_status=r.get("site_status"),
			address=r["address"], latitude=r["lat"], longitude=r["lon"], map_url=r["map"],
			confidence=r["confidence"], locations=r["locations"], listings=r["listings"], lead=r.get("lead")))
		row["industry"] = r["industry"]
		m = r.get("mca")
		row["mca"] = {"cin": m["cin"], "status": m["status"], "class": m["class"], "registered": m["registered"],
					  "year": int(m["registered"][:4]) if (m.get("registered") or "")[:4].isdigit() else None,
					  "paid": m["paid_capital"], "paid_value": m["paid_value"], "active": m["active"],
					  "industry": m["industry"]} if m else None
		out.append(row)
	return {"rows": out, "took": round(time.time() - start, 2), "register": register_status(state)}


@frappe.whitelist()
def add_leads(state, city, keys, area=None, industries=None, keyword=None):
	"""Save the ticked companies as LeadAI Company, then create or update their Leads."""
	from .api import create_leads
	from .jobs import save_company

	frappe.has_permission("Lead", "create", throw=True)
	keys = set(as_list(keys))
	if not keys:
		frappe.throw(_("Tick at least one company"))
	rows = [r for r in run_find(state, city, area, industries, keyword) if r["key"] in keys]
	if not rows:
		frappe.throw(_("These companies are no longer in the results. Please search again."))
	place = frappe._dict(state=state, city=city)
	names = [save_company(r, place) for r in rows]
	picked = {r["industry"] for r in rows}
	industry = picked.pop() if len(picked) == 1 and not keyword else None
	result = create_leads(names, industry)
	if not result.get("queued"):
		key_of = dict(zip(names, (r["key"] for r in rows)))
		result["leads"] = {key_of[n]: lead for n, lead in result["leads"].items() if n in key_of}
	return result


@frappe.whitelist()
def register_state(state):
	"""For the Finder page: poll while a state's register is downloading."""
	from .api import india

	frappe.has_permission("LeadAI Company", "read", throw=True)
	if state not in india():
		frappe.throw(_("Choose a state from the list"))
	return register_status(state)
