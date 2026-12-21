"""Turn LeadAI companies into ERPNext Leads without creating duplicates.

An existing Lead is found by, in order: LeadAI company ID, website domain, phone (last 10
digits), email. A found Lead only gets its empty fields filled; nothing a salesperson typed
is overwritten.
"""

import json
import re
from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.utils import now_datetime

FREEMAIL = {"gmail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "hotmail.com", "outlook.com", "rediffmail.com",
			"live.com", "icloud.com", "ymail.com", "aol.com", "msn.com", "protonmail.com", "zoho.com", "googlemail.com"}


# LeadAI fields a salesperson may correct: filled only while empty, never overwritten.
TYPED = {"leadai_call_result", "leadai_call_date", "leadai_call_number", "leadai_established", "leadai_employees",
		 "leadai_turnover", "leadai_contact_role", "leadai_contact_source", "leadai_products"}


def digits(phone):
	return re.sub(r"\D", "", phone or "")[-10:]


def domain(url):
	if not url:
		return ""
	try:
		host = urlparse(url if "://" in url else "http://" + url).hostname or ""
	except ValueError:
		return ""
	return host.lower().removeprefix("www.")


def lines(text):
	return [x.strip() for x in (text or "").splitlines() if x.strip()]


class LeadIndex:
	"""Every existing Lead's ID, website, phones and email, loaded once per batch."""

	def __init__(self):
		meta = frappe.get_meta("Lead")
		fields = ["name"] + [f for f in ("leadai_key", "website", "email_id", "mobile_no", "phone", "whatsapp_no")
							 if meta.get_field(f)]
		self.by = {"key": {}, "web": {}, "phone": {}, "email": {}}
		for lead in frappe.get_all("Lead", fields=fields, limit_page_length=0, order_by="creation asc"):
			self.add(lead.name, lead)

	def add(self, name, lead):
		get = lead.get
		if get("leadai_key"):
			self.by["key"].setdefault(get("leadai_key"), name)
		d = domain(get("website"))
		if d:
			self.by["web"].setdefault(d, name)
		for f in ("mobile_no", "phone", "whatsapp_no"):
			if len(digits(get(f))) == 10:
				self.by["phone"].setdefault(digits(get(f)), name)
		if get("email_id"):
			self.by["email"].setdefault(get("email_id").strip().lower(), name)

	def find(self, company):
		"""(lead name, what matched) or (None, None)."""
		if company.company_key in self.by["key"]:
			return self.by["key"][company.company_key], "company ID"
		d = domain(company.website)
		if d and company.site_status in ("ok", "pending", "unreachable") and d in self.by["web"]:
			return self.by["web"][d], "website"
		for p in lines(company.phones):
			if len(digits(p)) == 10 and digits(p) in self.by["phone"]:
				return self.by["phone"][digits(p)], "phone"
		for e in lines(company.emails):
			if e.lower() in self.by["email"]:
				return self.by["email"][e.lower()], "email"
		return None, None


def lead_values(company, settings, industry=None):
	"""Field values for a Lead, using only fields this ERPNext version has."""
	info = json.loads(company.phone_info or "{}") if isinstance(company.phone_info, str) else (company.phone_info or {})
	phones = lines(company.phones)
	mobile = next((p for p in phones if info.get(p, {}).get("type") == "Mobile"), None)
	landline = next((p for p in phones if info.get(p, {}).get("type") == "Landline"), None)
	other = [p for p in phones if p not in (mobile, landline)]
	if not mobile and other:
		mobile = other.pop(0)
	if not landline and other:
		landline = other.pop(0)
	main = mobile or landline
	first = last = None
	if company.contact_person:
		parts = company.contact_person.split()
		first, last = parts[0], " ".join(parts[1:]) or None

	values = {
		"company_name": company.company_name[:140],
		"first_name": first,
		"last_name": last,
		"email_id": (lines(company.emails) or [None])[0],
		"mobile_no": mobile,
		"phone": landline,
		"website": company.website,
		"city": company.city,
		"state": company.state,
		"country": settings.country,
		"source": settings.lead_source,
		"utm_source": settings.lead_source,  # ERPNext 15+
		"industry": industry,
		"leadai_key": company.company_key,
		"leadai_company": company.name,
		"leadai_contact_role": company.contact_role,
		"leadai_contact_source": company.contact_source,
		"leadai_phone_type": (info.get(main) or {}).get("type") if main else None,
		"leadai_phone_on_website": 1 if any(i.get("on_site") for i in info.values()) else 0,
		"leadai_confidence": company.confidence,
		"leadai_products": company.products,
		"leadai_also_known_as": company.also_known_as,
		"leadai_related": company.related,
		"leadai_map": company.map_url,
		"leadai_latitude": company.latitude,
		"leadai_longitude": company.longitude,
		"leadai_last_checked": company.last_checked or now_datetime(),
		"leadai_trust": company.trust,
		"leadai_trust_reasons": company.trust_reasons,
		"leadai_established": company.established,
		"leadai_employees": company.employees,
		"leadai_turnover": company.turnover,
		"leadai_size_estimate": (f"{company.size_estimate} (~{company.building_m2:,} m²)" if company.building_m2
								 else company.size_estimate),
		"leadai_mca_cin": company.mca_cin,
		"leadai_mca_status": company.mca_status,
		"leadai_paid_capital": company.mca_paid_capital,
	}
	meta = frappe.get_meta("Lead")
	return {k: v for k, v in values.items() if v not in (None, "") and meta.get_field(k)}


def industry_type(name):
	"""The search's industry as an ERPNext Industry Type, created if missing."""
	if not name or not frappe.db.exists("DocType", "Industry Type"):
		return None
	if not frappe.db.exists("Industry Type", name):
		frappe.get_doc({"doctype": "Industry Type", "industry": name}).insert(ignore_permissions=True)
	return name


def create_leads(companies, industry=None):
	"""companies: LeadAI Company names. Returns counts and per-company problems."""
	settings = frappe.get_single("LeadAI Settings")
	index = LeadIndex()
	industry = industry_type(industry)
	result = {"created": 0, "updated": 0, "unchanged": 0, "failed": 0, "errors": [], "leads": {}}

	for name in companies:
		company = frappe.get_doc("LeadAI Company", name)
		values = lead_values(company, settings, industry)
		match, why = index.find(company)
		try:
			if match:
				lead = frappe.get_doc("Lead", match)
				changed = False
				for field, value in values.items():
					own = field.startswith("leadai_") and field not in TYPED
					if (own or not lead.get(field)) and lead.get(field) != value:
						if field == "email_id" and lead.get(field):
							continue
						lead.set(field, value)
						changed = True
				if changed:
					lead.save()
					result["updated"] += 1
				else:
					result["unchanged"] += 1
			else:
				lead = frappe.get_doc({"doctype": "Lead", **values})
				lead.insert()
				result["created"] += 1
			index.add(lead.name, lead.as_dict())
			if company.lead != lead.name:
				frappe.db.set_value("LeadAI Company", company.name, "lead", lead.name, update_modified=False)
			result["leads"][name] = lead.name
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			result["failed"] += 1
			result["errors"].append(f"{company.company_name}: {e}")
			frappe.log_error(title=_("LeadAI: could not create Lead"), message=frappe.get_traceback())
	return result


def mark_existing(company_names):
	"""Link companies to Leads that already exist, so the search page can show them."""
	index = LeadIndex()
	for name in company_names:
		company = frappe.get_doc("LeadAI Company", name)
		if company.lead and frappe.db.exists("Lead", company.lead):
			continue
		match, _why = index.find(company)
		if match and match != company.lead:
			frappe.db.set_value("LeadAI Company", name, "lead", match, update_modified=False)


def run_in_background(companies, industry, user):
	frappe.set_user(user)
	result = create_leads(companies, industry)
	frappe.publish_realtime("leadai_leads_created", result, user=user)
	frappe.publish_realtime(
		"msgprint",
		_("LeadAI: {0} Leads created, {1} updated, {2} unchanged, {3} failed").format(
			result["created"], result["updated"], result["unchanged"], result["failed"]),
		user=user,
	)
