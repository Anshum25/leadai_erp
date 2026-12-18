"""Call results from the Lead form feed back into every later search."""

import re

import frappe


def digits(p):
	return re.sub(r"\D", "", p or "")[-10:]


def on_lead_update(doc, method=None):
	result = doc.get("leadai_call_result")
	if not result or result == "Not called":
		return
	if not (doc.has_value_changed("leadai_call_result") or doc.has_value_changed("leadai_call_number")
			or doc.has_value_changed("leadai_call_date")):
		return
	number = digits(doc.get("leadai_call_number") or doc.get("mobile_no") or doc.get("phone"))
	if len(number) != 10:
		return
	key = doc.get("leadai_key") or ""
	name = frappe.db.get_value("LeadAI Phone Check", {"phone": number, "company_key": key})
	values = {"result": result, "call_date": doc.get("leadai_call_date") or frappe.utils.today(), "lead": doc.name,
			  "checked_by": frappe.session.user}
	if name:
		frappe.db.set_value("LeadAI Phone Check", name, values)
	else:
		frappe.get_doc({"doctype": "LeadAI Phone Check", "phone": number, "company_key": key, **values}).insert(
			ignore_permissions=True)
	company = doc.get("leadai_company")
	if company and frappe.db.exists("LeadAI Company", company):
		from .jobs import refresh_trust

		level, reasons = refresh_trust(company)
		if frappe.get_meta("Lead").get_field("leadai_trust"):
			doc.db_set({"leadai_trust": level, "leadai_trust_reasons": "\n".join(reasons)}, update_modified=False)
