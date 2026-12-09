"""Background job: run one LeadAI search and keep its results in the site database."""

import asyncio
import json
import os
import time

import frappe
from frappe import _
from frappe.utils import now_datetime

JOB_TIMEOUT = 3600  # seconds; big cities with many websites can take a while
SAVE_EVERY = 2  # seconds between progress saves while websites are checked


def enqueue_search(search):
	frappe.enqueue(
		"leadai_erp.leadai.jobs.run_search",
		queue="long",
		timeout=JOB_TIMEOUT,
		job_id=f"leadai-search-{search}",
		deduplicate=True,
		enqueue_after_commit=True,
		search=search,
	)


def configure():
	"""Pass LeadAI Settings to the engine. Must run before the engine is imported."""
	s = frappe.get_single("LeadAI Settings")
	os.environ["LEADAI_SITES"] = str(max(1, s.websites_at_once or 8))
	os.environ["LEADAI_BROWSERS"] = "1"
	os.environ["LEADAI_BROWSER"] = "1" if s.use_browser else "0"


def company_values(row, search):
	return {
		"company_name": row["name"][:255],
		"company_key": row["key"][:255],
		"category": (row["category"] or "")[:140],
		"city": search.city,
		"state": search.state,
		"confidence": row["confidence"],
		"other_script_name": (row.get("other_script_name") or "")[:255],
		"also_known_as": "\n".join(row["also_known_as"]),
		"products": "\n".join(row["products"]),
		"related": "\n".join(row["related"]),
		"address": row["address"],
		"latitude": row["lat"],
		"longitude": row["lon"],
		"map_url": row["map"][:140],
		"listings": row["listings"],
		"locations": json.dumps(row["locations"]),
		**checked_values(row),
	}


def checked_values(row):
	"""Fields that change once the company's website has been checked."""
	return {
		"phones": "\n".join(row["phones"]),
		"phone_info": json.dumps(row.get("phone_info") or {}),
		"emails": "\n".join(row["emails"]),
		"email_ok": 1 if row.get("email_ok") else 0,
		"email_source": (row.get("email_source") or "")[:1000],
		"website": (row.get("website") or "")[:1000],
		"site_status": row.get("site_status") or "none",
		"contact_person": (row.get("contact") or "")[:140],
		"contact_role": (row.get("contact_role") or "")[:140],
		"contact_source": (row.get("contact_source") or "")[:1000],
		"last_checked": now_datetime(),
	}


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


def run_search(search):
	configure()
	from leadai_erp.engine import places

	from .leads import mark_existing

	doc = frappe.get_doc("LeadAI Search", search)
	start = time.time()
	try:
		set_status(search, status="Finding", error=None)
		geo = asyncio.run(places.locate_city(doc.state, doc.city))
		area = None
		if doc.area:
			area = next((a for a in asyncio.run(places.list_areas(doc.state, doc.city)) if a["name"] == doc.area), None)
			if not area:
				raise ValueError(_("Area {0} was not found in {1}").format(doc.area, doc.city))
		rows = places.find_companies(doc.state, doc.city, geo, doc.industry, (doc.custom_words or "").strip(), area)

		names = []
		for i, row in enumerate(rows):
			names.append(save_company(row, doc))
			frappe.get_doc({"doctype": "LeadAI Search Result", "search": search, "company": names[-1],
							"position": i + 1, "done_seq": 0}).insert(ignore_permissions=True)
		mark_existing(names)
		set_status(search, status="Checking websites", total=len(rows), done=0)

		results = dict(frappe.get_all("LeadAI Search Result", {"search": search}, ["company", "name"], as_list=True))
		asyncio.run(check_websites(search, rows, names, results))
		if frappe.db.get_value("LeadAI Search", search, "status") != "Stopped":
			set_status(search, status="Done", took=round(time.time() - start, 1))
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title=_("LeadAI search failed"), message=frappe.get_traceback())
		set_status(search, status="Failed", error=str(e)[:500] or type(e).__name__, took=round(time.time() - start, 1))


async def check_websites(search, rows, names, results):
	from leadai_erp.engine.enrich import Enricher

	enricher = Enricher()
	state = {"seq": 0, "saved": time.time(), "stopped": False}

	async def one(i):
		if state["stopped"]:
			return
		try:
			await enricher.enrich(rows[i])
		except Exception:  # one bad website must not stop the others
			rows[i]["site_status"] = "unreachable"
		state["seq"] += 1
		frappe.db.set_value("LeadAI Company", names[i], checked_values(rows[i]))
		frappe.db.set_value("LeadAI Search Result", results[names[i]], "done_seq", state["seq"], update_modified=False)
		if time.time() - state["saved"] > SAVE_EVERY:
			state["saved"] = time.time()
			frappe.db.set_value("LeadAI Search", search, "done", state["seq"], update_modified=False)
			frappe.db.commit()
			state["stopped"] = frappe.db.get_value("LeadAI Search", search, "status") == "Stopped"

	try:
		await asyncio.gather(*(one(i) for i in range(len(rows))))
	finally:
		await enricher.close()
		frappe.db.set_value("LeadAI Search", search, "done", state["seq"], update_modified=False)
		frappe.db.commit()
