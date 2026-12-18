"""Background jobs: run a LeadAI search, check companies again, update the government register."""

import asyncio
import json
import os
import time
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import now_datetime

JOB_TIMEOUT = 3600  # seconds; big cities with many websites can take a while
SAVE_EVERY = 2  # seconds between progress saves while websites are checked


def enqueue_search(search):
	frappe.enqueue("leadai_erp.leadai.jobs.run_search", queue="long", timeout=JOB_TIMEOUT,
				   job_id=f"leadai-search-{search}", deduplicate=True, enqueue_after_commit=True, search=search)


def enqueue_register(state, user=None):
	frappe.enqueue("leadai_erp.leadai.jobs.update_register", queue="long", timeout=JOB_TIMEOUT,
				   job_id=f"leadai-register-{state}", deduplicate=True, enqueue_after_commit=True, state=state, user=user)


def configure():
	"""Pass LeadAI Settings to the engine. Must run before the engine is imported."""
	s = frappe.get_single("LeadAI Settings")
	os.environ["LEADAI_SITES"] = str(max(1, s.websites_at_once or 8))
	os.environ["LEADAI_BROWSERS"] = "1"
	os.environ["LEADAI_BROWSER"] = "1" if s.use_browser else "0"
	return s


def api_key(settings):
	return settings.get_password("data_gov_key", raise_exception=False) if settings.data_gov_key else None


# ---------- company <-> engine row ----------

def lines(text):
	return [x for x in (text or "").splitlines() if x.strip()]


def company_values(row, search):
	values = {
		"company_name": row["name"][:255],
		"company_key": row["key"][:255],
		"category": (row.get("category") or "")[:140],
		"city": search.city,
		"state": search.state,
		"confidence": row.get("confidence") or 0,
		"other_script_name": (row.get("other_script_name") or "")[:255],
		"also_known_as": "\n".join(row.get("also_known_as") or []),
		"products": "\n".join(row.get("products") or []),
		"related": "\n".join(row.get("related") or []),
		"address": row.get("address"),
		"latitude": row.get("lat"),
		"longitude": row.get("lon"),
		"map_url": (row.get("map") or "")[:140],
		"listings": row.get("listings") or 0,
		"locations": json.dumps(row.get("locations") or []),
		"sources": ", ".join(row.get("sources") or [])[:140],
		"listing_updated": row.get("listing_updated"),
		"registered_only": 1 if row.get("registered_only") else 0,
		**register_values(row),
		**checked_values(row),
	}
	return values


def register_values(row):
	m = row.get("mca") or {}
	return {
		"mca_cin": m.get("cin"), "mca_name": (m.get("name") or "")[:255], "mca_status": m.get("status"),
		"mca_class": m.get("class"), "mca_registered": m.get("registered"), "mca_paid_capital": m.get("paid_capital"),
		"mca_authorised_capital": m.get("authorised_capital"), "mca_industry": (m.get("industry") or "")[:255],
		"mca_address": m.get("address"),
	}


def best_established(row):
	"""Register date first, then the website's own words, then domain age (marked as such)."""
	m = row.get("mca") or {}
	if m.get("registered"):
		return m["registered"][:4], "Government register (MCA)"
	if row.get("established"):
		return row["established"], row.get("established_source")
	if row.get("domain_since"):
		return f"~{row['domain_since'][:4]}", "Website domain first registered (rough)"
	return None, None


def checked_values(row):
	"""Fields that change once the company has been checked."""
	est, est_src = best_established(row)
	return {
		"phones": "\n".join(row.get("phones") or []),
		"phone_info": json.dumps(row.get("phone_info") or {}),
		"emails": "\n".join(row.get("emails") or []),
		"email_ok": 1 if row.get("email_ok") else 0,
		"email_source": (row.get("email_source") or "")[:1000],
		"website": (row.get("website") or "")[:1000],
		"site_status": row.get("site_status") or "none",
		"contact_person": (row.get("contact") or "")[:140],
		"contact_role": (row.get("contact_role") or "")[:140],
		"contact_source": (row.get("contact_source") or "")[:1000],
		"established": est,
		"established_source": (est_src or "")[:1000],
		"employees": row.get("employees"),
		"employees_source": (row.get("employees_source") or "")[:1000],
		"turnover": row.get("turnover"),
		"turnover_source": (row.get("turnover_source") or "")[:1000],
		"domain_since": row.get("domain_since"),
		"trust": row.get("trust") or "Found",
		"trust_reasons": "\n".join(row.get("trust_reasons") or []),
		"warnings": "\n".join(row.get("warnings") or []),
		"last_checked": now_datetime(),
	}


def row_from_company(doc):
	"""Rebuild the engine's row from a saved company, to check it again."""
	info = json.loads(doc.phone_info or "{}") if isinstance(doc.phone_info, str) else (doc.phone_info or {})
	locations = json.loads(doc.locations or "[]") if isinstance(doc.locations, str) else (doc.locations or [])
	mca = {k: doc.get("mca_" + k) for k in ("cin", "name", "status", "class", "registered", "paid_capital",
											   "authorised_capital", "industry", "address")} if doc.mca_cin else None
	if mca and mca.get("registered"):
		mca["registered"] = str(mca["registered"])
	return {
		"name": doc.company_name, "key": doc.company_key, "category": doc.category, "phones": lines(doc.phones),
		"phone_info": info, "emails": lines(doc.emails), "email_ok": doc.email_ok, "email_source": doc.email_source,
		"website": doc.website or None, "website_guessed": False,
		"site_status": "pending" if doc.website else "none", "contact": None, "contact_role": None, "contact_source": None,
		"lat": doc.latitude, "lon": doc.longitude, "listings": doc.listings, "locations": locations,
		"sources": [x.strip() for x in (doc.sources or "").split(",") if x.strip()],
		"listing_updated": str(doc.listing_updated) if doc.listing_updated else None, "mca": mca,
		"also_known_as": lines(doc.also_known_as), "products": lines(doc.products), "related": lines(doc.related),
		"other_script_name": doc.other_script_name, "address": doc.address, "map": doc.map_url,
		"confidence": doc.confidence, "registered_only": doc.registered_only,
	}


def call_results(phones=None):
	"""{last 10 digits: (result, date)}: the newest call result for each number."""
	filters = {"phone": ["in", list(phones)]} if phones is not None else {}
	if phones is not None and not phones:
		return {}
	out = {}
	for r in frappe.get_all("LeadAI Phone Check", filters, ["phone", "result", "call_date", "modified"],
							order_by="modified asc", limit_page_length=0):
		out[r.phone] = (r.result, str(r.call_date or r.modified)[:10])
	return out


def all_digits(rows):
	from leadai_erp.engine.trust import digits

	return {digits(p) for r in rows for p in r.get("phones") or [] if len(digits(p)) == 10}


def save_company(row, search):
	values = company_values(row, search)
	name = frappe.db.get_value("LeadAI Company", {"company_key": values["company_key"]})
	if name:
		doc = frappe.get_doc("LeadAI Company", name)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		doc = frappe.get_doc({"doctype": "LeadAI Company", **values}).insert(ignore_permissions=True)
	return doc.name


def set_status(search, **values):
	frappe.db.set_value("LeadAI Search", search, values, update_modified=False)
	frappe.db.commit()


def add_note(search, text):
	old = frappe.db.get_value("LeadAI Search", search, "note") or ""
	set_status(search, note=(old + "\n" + text).strip()[:1000])


# ---------- the search ----------

def registered_extras(rows, doc, area, settings):
	"""Match the register, and return registered companies of this industry the map does not have."""
	from leadai_erp.engine import mca
	from leadai_erp.engine.industries import INDUSTRIES

	if not mca.state_file(doc.state).exists():
		if api_key(settings):
			enqueue_register(doc.state)
			add_note(doc.name, _("Downloading the government company register for {0}. It will be used from the next search.").format(doc.state))
		return []
	if not mca.is_current(doc.state) and api_key(settings):
		enqueue_register(doc.state)
	if doc.custom_words:
		import re

		words = [re.escape(w.strip().lower()) for w in doc.custom_words.split(",") if w.strip()]
		name_rx = r"\b(" + "|".join(words) + ")"
	else:
		name_rx = r"\b(" + "|".join(INDUSTRIES[doc.industry][1]) + ")"
	extras = mca.match(rows, doc.state, doc.city, area, name_rx)
	out = []
	for m in extras:
		q = f"{m['name']}, {m['address']}"
		out.append({"name": m["name"], "key": f"cin:{m['cin']}", "category": m["industry"], "phones": [], "phone_info": {},
					"emails": [], "website": None, "website_guessed": False, "site_status": "none", "address": m["address"],
					"lat": None, "lon": None, "map": "https://www.google.com/maps/search/?api=1&query=" + quote(q[:200]),
					"listings": 0, "locations": [], "sources": ["Government register"], "mca": m, "registered_only": True,
					"also_known_as": [], "products": [], "related": [], "confidence": 0})
	return out


def run_search(search):
	settings = configure()
	from leadai_erp.engine import places, trust

	from .leads import mark_existing

	doc = frappe.get_doc("LeadAI Search", search)
	start = time.time()
	try:
		set_status(search, status="Finding", error=None, note=None)
		geo = asyncio.run(places.locate_city(doc.state, doc.city))
		area = None
		if doc.area:
			areas = asyncio.run(places.list_areas(doc.state, doc.city))
			area = next((a for a in areas if doc.area in (a["label"], a["name"])), None)
			if not area:
				raise ValueError(_("Area {0} was not found in {1}").format(doc.area, doc.city))
		rows = places.find_companies(doc.state, doc.city, geo, doc.industry, (doc.custom_words or "").strip(), area)
		try:
			rows += registered_extras(rows, doc, area, settings)
		except Exception:
			frappe.log_error(title=_("LeadAI: register matching failed"), message=frappe.get_traceback())
		calls = call_results(all_digits(rows))
		for row in rows:
			trust.assess(row, calls)

		names = []
		for i, row in enumerate(rows):
			names.append(save_company(row, doc))
			frappe.get_doc({"doctype": "LeadAI Search Result", "search": search, "company": names[-1],
							"position": i + 1, "done_seq": 0}).insert(ignore_permissions=True)
		mark_existing(names)
		set_status(search, status="Checking websites", total=len(rows), done=0)

		results = dict(frappe.get_all("LeadAI Search Result", {"search": search}, ["company", "name"], as_list=True))
		asyncio.run(check_websites(search, rows, names, results, calls))
		if frappe.db.get_value("LeadAI Search", search, "status") == "Stopped":
			return
		if settings.measure_buildings:
			set_status(search, status="Measuring buildings")
			try:
				measure(rows, names, doc, geo)
			except Exception:
				frappe.log_error(title=_("LeadAI: building sizes failed"), message=frappe.get_traceback())
				add_note(search, _("Company size from buildings is not available right now."))
		set_status(search, status="Done", took=round(time.time() - start, 1))
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title=_("LeadAI search failed"), message=frappe.get_traceback())
		set_status(search, status="Failed", error=str(e)[:500] or type(e).__name__, took=round(time.time() - start, 1))


def measure(rows, names, doc, geo):
	from leadai_erp.engine import buildings, places

	buildings.measure(rows, doc.state, doc.city, geo, places.city_file(doc.state, doc.city, geo))
	for row, name in zip(rows, names):
		if "size_estimate" in row:
			frappe.db.set_value("LeadAI Company", name, {"building_m2": row.get("building_m2"),
														 "size_estimate": row["size_estimate"]}, update_modified=False)
	frappe.db.commit()


async def check_websites(search, rows, names, results, calls, fresh=False):
	from leadai_erp.engine import trust
	from leadai_erp.engine.enrich import Enricher

	enricher = Enricher()
	state = {"seq": 0, "saved": time.time(), "stopped": False}

	async def one(i):
		if state["stopped"]:
			return
		try:
			await enricher.enrich(rows[i], fresh)
		except Exception:  # one bad website must not stop the others
			rows[i]["site_status"] = "unreachable"
		trust.assess(rows[i], calls)
		state["seq"] += 1
		frappe.db.set_value("LeadAI Company", names[i], checked_values(rows[i]))
		if results:
			frappe.db.set_value("LeadAI Search Result", results[names[i]], "done_seq", state["seq"], update_modified=False)
		if time.time() - state["saved"] > SAVE_EVERY:
			state["saved"] = time.time()
			if search:
				frappe.db.set_value("LeadAI Search", search, "done", state["seq"], update_modified=False)
			frappe.db.commit()
			if search:
				state["stopped"] = frappe.db.get_value("LeadAI Search", search, "status") == "Stopped"

	try:
		await asyncio.gather(*(one(i) for i in range(len(rows))))
	finally:
		await enricher.close()
		if search:
			frappe.db.set_value("LeadAI Search", search, "done", state["seq"], update_modified=False)
		frappe.db.commit()


# ---------- check again ----------

def recheck(companies, user=None):
	"""Read the websites of these companies again now and redo every check."""
	configure()
	from leadai_erp.engine import mca, trust

	docs = [frappe.get_doc("LeadAI Company", c) for c in companies]
	rows = [row_from_company(d) for d in docs]
	groups = {}  # a register downloaded since the search may have the company now
	for d, row in zip(docs, rows):
		if d.state and mca.state_file(d.state).exists() and not row["registered_only"]:
			groups.setdefault((d.state, d.city or ""), []).append((d, row))
	for (state, city), pairs in groups.items():
		mca.match([row for _d, row in pairs], state, city)
		for d, row in pairs:
			frappe.db.set_value("LeadAI Company", d.name, register_values(row))
	calls = call_results(all_digits(rows))
	asyncio.run(check_websites(None, rows, [d.name for d in docs], None, calls, fresh=True))
	if user:
		frappe.publish_realtime("leadai_rechecked", {"companies": companies}, user=user)


def refresh_trust(company):
	"""Redo the trust level after a call result, without reading the website."""
	from leadai_erp.engine import trust

	doc = frappe.get_doc("LeadAI Company", company)
	row = row_from_company(doc)
	row["site_status"] = doc.site_status
	row["phone_info"] = json.loads(doc.phone_info or "{}") if isinstance(doc.phone_info, str) else (doc.phone_info or {})
	trust.assess(row, call_results(all_digits([row])))
	frappe.db.set_value("LeadAI Company", company, {"trust": row["trust"], "trust_reasons": "\n".join(row["trust_reasons"]),
													 "warnings": "\n".join(row["warnings"]),
													 "phone_info": json.dumps(row["phone_info"])}, update_modified=False)
	return row["trust"], row["trust_reasons"]


# ---------- government register ----------

def update_register(state, user=None):
	from leadai_erp.engine import mca

	settings = frappe.get_single("LeadAI Settings")
	key = api_key(settings)
	if not key:
		return
	last = {"t": 0}

	def progress(done, total):
		if time.time() - last["t"] > 10 or done >= total:
			last["t"] = time.time()
			if user:
				frappe.publish_realtime("leadai_register_progress", {"state": state, "done": done, "total": total}, user=user)

	try:
		count = mca.download(state, key, progress)
		status = _("{0}: {1} companies, government data of {2}, downloaded {3}").format(
			state, f"{count:,}", (mca.info(state) or {}).get("updated", "")[:10], frappe.utils.today())
	except mca.KeyError_ as e:
		status = f"{state}: {e}"
	except Exception as e:
		frappe.log_error(title=_("LeadAI: register download failed"), message=frappe.get_traceback())
		status = f"{state}: " + _("download failed ({0}). It is tried again on the next search.").format(str(e)[:200])
	old = [x for x in (frappe.db.get_single_value("LeadAI Settings", "register_states") or "").splitlines()
		   if x and not x.startswith(state + ":")]
	frappe.db.set_single_value("LeadAI Settings", "register_states", "\n".join(sorted(old + [status])))
	frappe.db.commit()
