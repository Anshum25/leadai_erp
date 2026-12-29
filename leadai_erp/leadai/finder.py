"""Instant company finder: filters the city's saved company data directly.

The only wait is the first time a city is used, while its company data is downloaded once.
Every result is kept in the site database (LeadAI Saved Search, one per filter) and shown again when anybody searches the same filter. "Load more" searches the whole
filter again in the background, on the newest map data, and replaces the saved result.
Companies are saved as LeadAI Company only when they are turned into Leads.
"""

import asyncio
import base64
import hashlib
import json
import time
import zlib

import frappe
from frappe import _
from frappe.utils import now_datetime

from .api import as_list, check_place, company_row

MAX_INDUSTRIES = 10
SAVED = "LeadAI Saved Search"
REFRESH_TIMEOUT = 1800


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


def parts_of(industries, keyword):
	"""The filter as single searches: [(industry, ""), ..., (None, keyword)]."""
	from leadai_erp.engine.industries import INDUSTRIES

	industries = [i for i in dict.fromkeys(as_list(industries)) if i in INDUSTRIES][:MAX_INDUSTRIES]
	keyword = " ".join((keyword or "").split())[:100]
	return [(i, "") for i in industries] + ([(None, keyword)] if keyword else [])


def find_place(state, city, area):
	from leadai_erp.engine import places

	if not area:
		return None
	place = next((a for a in asyncio.run(places.list_areas(state, city)) if area in (a["label"], a["name"])), None)
	if not place:
		frappe.throw(_("Area {0} was not found in {1}").format(area, city))
	return place


def run_find(state, city, area=None, industries=None, keyword=None):
	"""(companies, when this filter was searched, was it already saved)."""
	check_place(state, city)
	parts = parts_of(industries, keyword)
	if not parts:
		frappe.throw(_("Pick at least one industry or type a keyword"))
	rows, searched_on = load_saved(state, city, area, parts)
	saved = rows is not None
	if not saved:
		rows, searched_on = search_filter(state, city, area, parts), now_datetime()
		store(state, city, area, parts, rows)
	for r in rows:
		r.setdefault("industry", parts[0][0] or parts[0][1])  # results saved by the first version
	rows.sort(key=lambda r: not r.get("new"))  # what the last "Load more" added comes first
	if rows:
		from leadai_erp.engine import mca

		try:
			mca.lookup(rows, state, city)  # government register: CIN, status, age, capital
		except Exception:
			frappe.log_error(title=_("LeadAI: register lookup failed"), message=frappe.get_traceback())
	return rows, searched_on, saved


def search_filter(state, city, area, parts):
	"""Search every industry and the keyword; a company found twice is listed once."""
	rows, seen = [], set()
	for industry, custom in parts:
		for r in search_now(state, city, area, industry, custom):
			if r["key"] not in seen:
				seen.add(r["key"])
				r["industry"] = industry or custom
				rows.append(r)
	return rows


def search_now(state, city, area, industry, custom):
	"""Filter the city's company data on this server."""
	from leadai_erp.engine import places

	data, geo_file = city_paths(state, city)
	if not (data.exists() and geo_file.exists()):
		frappe.throw(_("The company data for {0} is still being prepared. Please wait a moment.").format(city))
	geo = json.loads(geo_file.read_text("utf-8"))
	return places.find_companies(state, city, geo, industry, custom, find_place(state, city, area), file=data)


# ---------- saved results ----------

def filter_key(*parts):
	return hashlib.sha1(json.dumps([str(p or "").strip().lower() for p in parts]).encode()).hexdigest()


def saved_key(state, city, area, parts):
	"""The same for everybody who picks the same filter, in any order."""
	industries = sorted(i for i, _k in parts if i)
	return filter_key(state, city, area, *(industries or [""]), next((k for _i, k in parts if k), ""))


def load_saved(state, city, area, parts):
	"""(companies, searched on), or (None, None) when this filter was never searched."""
	saved = frappe.db.get_value(SAVED, saved_key(state, city, area, parts), ["results", "searched_on"], as_dict=True)
	if not saved or not saved.results:
		return None, None
	try:
		return json.loads(zlib.decompress(base64.b64decode(saved.results))), saved.searched_on
	except (ValueError, zlib.error):  # damaged: search again
		return None, None


def filter_title(industries, keyword, area, city):
	what = ", ".join([*industries, *([f'"{keyword}"'] if keyword else [])])
	return f"{what} - {area + ', ' if area else ''}{city}"[:255]


def store(state, city, area, parts, rows):
	"""Keep this result. A keyword that finds nothing is not kept: it is often half typed."""
	from leadai_erp.engine import places

	key = saved_key(state, city, area, parts)
	industries, keyword = [i for i, _k in parts if i], next((k for _i, k in parts if k), None)
	exists = frappe.db.exists(SAVED, key)
	if not rows and keyword and not exists:
		return
	values = {
		"total": len(rows), "new_companies": sum(1 for r in rows if r.get("new")), "searched_on": now_datetime(),
		"searched_by": frappe.session.user, "data_release": places.city_release(state, city),
		"results": base64.b64encode(zlib.compress(json.dumps(rows, default=str).encode())).decode(),
	}
	if exists:
		frappe.db.set_value(SAVED, key, values)
	else:
		frappe.get_doc({"doctype": SAVED, "filter_key": key, "title": filter_title(industries, keyword, area, city), "state": state,
						"city": city, "area": area or None, "industry": "\n".join(industries), "keyword": keyword, **values}).insert(
			ignore_permissions=True, ignore_if_duplicate=True)  # two people can search the same filter at once


@frappe.whitelist()
def saved_filter(name):
	"""The filter of one LeadAI Search Result row, to show it on the Finder page."""
	frappe.has_permission(SAVED, "read", throw=True)
	s = frappe.db.get_value(SAVED, name, ["state", "city", "area", "industry", "keyword"], as_dict=True)
	if not s:
		return None
	return {"state": s.state, "city": s.city, "area": s.area, "industries": (s.industry or "").splitlines(), "keyword": s.keyword or ""}


# ---------- Load more: search the whole filter again ----------

def refresh_key(kind, state, city, area, industries, keyword):
	return f"leadai-refresh-{kind}:" + filter_key(state, city, area, *sorted(str(p) for p in parts_of(industries, keyword)))


@frappe.whitelist()
def load_more(state, city, area=None, industries=None, keyword=None):
	"""Search this filter again in the background; the page polls load_more_status."""
	frappe.has_permission("LeadAI Company", "read", throw=True)
	check_place(state, city)
	if not parts_of(industries, keyword):
		frappe.throw(_("Pick at least one industry or type a keyword"))
	args = dict(state=state, city=city, area=area or None, industries=as_list(industries), keyword=keyword)
	running = refresh_key("running", **args)
	if not frappe.cache.get_value(running):
		frappe.cache.delete_value(refresh_key("result", **args))
		frappe.cache.set_value(running, 1, expires_in_sec=REFRESH_TIMEOUT)
		try:
			frappe.enqueue("leadai_erp.leadai.finder.refresh_saved", queue="long", timeout=REFRESH_TIMEOUT, **args)
		except Exception:
			frappe.cache.delete_value(running)
			raise
	return {"running": True}


@frappe.whitelist()
def load_more_status(state, city, area=None, industries=None, keyword=None):
	"""{"running": True} or {"running": False, "error" or "note"}."""
	frappe.has_permission("LeadAI Company", "read", throw=True)
	args = dict(state=state, city=city, area=area or None, industries=as_list(industries), keyword=keyword)
	if frappe.cache.get_value(refresh_key("running", **args)):
		return {"running": True}
	return {"running": False, **(frappe.cache.get_value(refresh_key("result", **args)) or {})}


def refresh_saved(state, city, area=None, industries=None, keyword=None):
	"""Background job: get the newest map data for the city, then search the whole filter again."""
	from leadai_erp.engine import places

	args = dict(state=state, city=city, area=area, industries=industries, keyword=keyword)
	result = {}
	try:
		geo = asyncio.run(places.locate_city(state, city))
		data = places.city_file(state, city, geo)  # downloads only when a newer monthly release is out
		if not places._current(data):
			result["note"] = _("The newest map data could not be downloaded, so the copy on this server was searched.")
		parts = parts_of(industries, keyword)
		old, _when = load_saved(state, city, area, parts)
		rows = search_filter(state, city, area, parts)
		if old is not None:
			known = {r["key"] for r in old} | {r.get("id") for r in old}
			for r in rows:
				if r["key"] not in known and r.get("id") not in known:
					r["new"] = True
		store(state, city, area, parts, rows)
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()  # the saved result stays as it was
		frappe.log_error(title="LeadAI: Load more failed", message=frappe.get_traceback())
		result = {"error": str(e)[:300] or type(e).__name__}
	finally:
		frappe.cache.set_value(refresh_key("result", **args), result, expires_in_sec=600)
		frappe.cache.delete_value(refresh_key("running", **args))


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
	rows, searched_on, saved = run_find(state, city, area, industries, keyword)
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
		row["new"] = bool(r.get("new"))
		m = r.get("mca")
		row["mca"] = {"cin": m["cin"], "status": m["status"], "class": m["class"], "registered": m["registered"],
					  "year": int(m["registered"][:4]) if (m.get("registered") or "")[:4].isdigit() else None,
					  "paid": m["paid_capital"], "paid_value": m["paid_value"], "active": m["active"],
					  "industry": m["industry"]} if m else None
		out.append(row)
	args = dict(state=state, city=city, area=area or None, industries=as_list(industries), keyword=keyword)
	return {"rows": out, "took": round(time.time() - start, 2), "register": register_status(state),
			"saved": saved, "searched_on": str(searched_on)[:19] if searched_on else None,
			"refreshing": bool(frappe.cache.get_value(refresh_key("running", **args)))}


@frappe.whitelist()
def add_leads(state, city, keys, area=None, industries=None, keyword=None):
	"""Save the ticked companies as LeadAI Company, then create or update their Leads."""
	from .api import create_leads
	from .jobs import save_company

	frappe.has_permission("Lead", "create", throw=True)
	keys = set(as_list(keys))
	if not keys:
		frappe.throw(_("Tick at least one company"))
	rows = [r for r in run_find(state, city, area, industries, keyword)[0] if r["key"] in keys]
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
