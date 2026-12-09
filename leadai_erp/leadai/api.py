"""Server methods used by the LeadAI Search page."""

import asyncio
import json
from pathlib import Path

import frappe
from frappe import _

MAX_RUNNING = 3  # searches running or waiting at the same time on this site
BACKGROUND_FROM = 50  # create Leads in the background from this many companies
COMPANY_FIELDS = ["name", "company_key", "company_name", "other_script_name", "category", "products", "also_known_as",
				  "related", "phones", "phone_info", "emails", "email_ok", "email_source", "website", "site_status",
				  "contact_person", "contact_role", "contact_source", "address", "latitude", "longitude", "map_url",
				  "confidence", "locations", "listings", "lead"]


def india():
	return json.loads((Path(__file__).parent.parent / "engine" / "india.json").read_text("utf-8"))


def as_list(value):
	if isinstance(value, str):
		value = json.loads(value) if value.strip().startswith("[") else [value]
	return list(value or [])


def check_place(state, city):
	if city not in india().get(state, []):
		frappe.throw(_("Choose a state and city from the list"))


@frappe.whitelist()
def get_options():
	from leadai_erp.engine.industries import INDUSTRIES

	return {"states": india(), "industries": list(INDUSTRIES)}


@frappe.whitelist()
def get_areas(state, city):
	check_place(state, city)
	from leadai_erp.engine import places

	try:
		return [a["name"] for a in asyncio.run(places.list_areas(state, city))]
	except Exception as e:
		frappe.log_error(title=_("LeadAI: area list failed"), message=frappe.get_traceback())
		frappe.throw(_("The area list is not available right now: {0}").format(e))


@frappe.whitelist()
def start_search(state, city, area=None, industry=None, custom_words=None):
	from leadai_erp.engine.industries import INDUSTRIES

	from .jobs import enqueue_search

	frappe.has_permission("LeadAI Search", "create", throw=True)
	check_place(state, city)
	custom_words = (custom_words or "").strip()[:100]
	if not custom_words and industry not in INDUSTRIES:
		frappe.throw(_("Choose an industry or type your own words"))
	busy = frappe.db.count("LeadAI Search", {"status": ["in", ["Queued", "Finding", "Checking websites"]]})
	if busy >= MAX_RUNNING:
		frappe.throw(_("{0} searches are already running. Please try again in a few minutes.").format(busy))
	doc = frappe.get_doc({"doctype": "LeadAI Search", "state": state, "city": city, "area": area or None,
						  "industry": None if custom_words else industry, "custom_words": custom_words or None,
						  "status": "Queued"}).insert()
	enqueue_search(doc.name)
	return doc.name


@frappe.whitelist()
def stop_search(search):
	doc = frappe.get_doc("LeadAI Search", search)
	doc.check_permission("write")
	if doc.status in ("Queued", "Finding", "Checking websites"):
		frappe.db.set_value("LeadAI Search", search, "status", "Stopped")
	return "Stopped"


def company_row(c):
	def lines(text):
		return [x for x in (text or "").splitlines() if x.strip()]

	def parsed(value, empty):
		if isinstance(value, str):
			try:
				return json.loads(value or "null") or empty
			except ValueError:
				return empty
		return value or empty

	return {
		"company": c.name, "key": c.company_key, "name": c.company_name, "other_script_name": c.other_script_name,
		"category": c.category, "products": lines(c.products), "also_known_as": lines(c.also_known_as),
		"related": lines(c.related), "phones": lines(c.phones), "phone_info": parsed(c.phone_info, {}),
		"emails": lines(c.emails), "email_ok": c.email_ok, "email_source": c.email_source, "website": c.website,
		"site_status": c.site_status, "contact": c.contact_person, "contact_role": c.contact_role,
		"contact_source": c.contact_source, "address": c.address, "lat": c.latitude, "lon": c.longitude,
		"map": c.map_url, "confidence": c.confidence, "locations": parsed(c.locations, []), "listings": c.listings,
		"lead": c.lead,
	}


@frappe.whitelist()
def get_progress(search, since=-1):
	"""since=-1: every row. Afterwards pass back the returned `since` to get only rows checked since."""
	doc = frappe.get_doc("LeadAI Search", search)
	doc.check_permission("read")
	since = int(since)
	filters = {"search": search}
	if since >= 0:
		filters["done_seq"] = [">", since]
	results = frappe.get_all("LeadAI Search Result", filters, ["company", "position", "done_seq"],
							 order_by="position asc", limit_page_length=0)
	companies = {}
	if results:
		for c in frappe.get_all("LeadAI Company", {"name": ["in", [r.company for r in results]]}, COMPANY_FIELDS,
								limit_page_length=0):
			companies[c.name] = c
	rows = []
	for r in results:
		if r.company in companies:
			rows.append({"i": r.position - 1, "checked": r.done_seq > 0, **company_row(companies[r.company])})
	return {
		"status": doc.status, "error": doc.error, "total": doc.total, "done": doc.done, "took": doc.took,
		"since": max([since, *[r.done_seq for r in results]]), "rows": rows,
		"search": {"state": doc.state, "city": doc.city, "area": doc.area, "industry": doc.industry,
				   "custom_words": doc.custom_words},
	}


@frappe.whitelist()
def create_leads(companies, industry=None):
	from .leads import create_leads as create, run_in_background

	frappe.has_permission("Lead", "create", throw=True)
	companies = [c for c in as_list(companies) if frappe.db.exists("LeadAI Company", c)]
	if not companies:
		frappe.throw(_("Tick at least one company"))
	if len(companies) >= BACKGROUND_FROM:
		frappe.enqueue(run_in_background, queue="long", timeout=3600, companies=companies, industry=industry,
					   user=frappe.session.user)
		return {"queued": True, "count": len(companies)}
	return create(companies, industry)
