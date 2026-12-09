"""Set up Lead custom fields, the "LeadAI" Lead Source and default settings.

Runs after install and after every migrate; safe to run again.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CALL_RESULTS = "\nNot called\nConnected - right company\nWrong number\nNot reachable\nSwitched off"


def lead_fields(after):
	fields = [
		dict(fieldname="leadai_section", fieldtype="Section Break", label="LeadAI", collapsible=1),
		dict(fieldname="leadai_key", fieldtype="Data", label="LeadAI Company ID", read_only=1, unique=1, length=255,
			 search_index=1, no_copy=1),
		dict(fieldname="leadai_company", fieldtype="Link", label="LeadAI Company", options="LeadAI Company",
			 read_only=1, no_copy=1),
		dict(fieldname="leadai_contact_role", fieldtype="Data", label="Contact role"),
		dict(fieldname="leadai_contact_source", fieldtype="Data", label="Contact found on", options="URL", length=1000),
		dict(fieldname="leadai_phone_type", fieldtype="Data", label="Phone type", read_only=1),
		dict(fieldname="leadai_phone_on_website", fieldtype="Check", label="Phone published on company website", read_only=1),
		dict(fieldname="leadai_confidence", fieldtype="Int", label="Listing confidence %", read_only=1),
		dict(fieldname="leadai_column_1", fieldtype="Column Break"),
		dict(fieldname="leadai_products", fieldtype="Small Text", label="Products"),
		dict(fieldname="leadai_also_known_as", fieldtype="Small Text", label="Also listed as"),
		dict(fieldname="leadai_related", fieldtype="Small Text", label="Related companies"),
		dict(fieldname="leadai_column_2", fieldtype="Column Break"),
		dict(fieldname="leadai_map", fieldtype="Data", label="Map", options="URL", length=500),
		dict(fieldname="leadai_latitude", fieldtype="Float", label="Latitude", precision="6", read_only=1),
		dict(fieldname="leadai_longitude", fieldtype="Float", label="Longitude", precision="6", read_only=1),
		dict(fieldname="leadai_last_checked", fieldtype="Datetime", label="Last checked", read_only=1, no_copy=1),
		dict(fieldname="leadai_call_result", fieldtype="Select", label="Call result", options=CALL_RESULTS, no_copy=1),
		dict(fieldname="leadai_call_date", fieldtype="Date", label="Call date", no_copy=1),
	]
	for df in fields:
		df["insert_after"] = after
		df["module"] = "LeadAI"
		after = df["fieldname"]
	return fields


def after_install():
	meta = frappe.get_meta("Lead")
	if meta.get_field("leadai_section"):
		after = frappe.db.get_value("Custom Field", {"dt": "Lead", "fieldname": "leadai_section"}, "insert_after")
	else:
		after = meta.fields[-1].fieldname  # put the LeadAI section at the end of the form
	create_custom_fields({"Lead": lead_fields(after)}, update=True)

	if not frappe.db.exists("Lead Source", "LeadAI"):
		frappe.get_doc({"doctype": "Lead Source", "source_name": "LeadAI"}).insert(ignore_permissions=True)

	settings = frappe.get_single("LeadAI Settings")
	settings.lead_source = settings.lead_source or "LeadAI"
	if not settings.country and frappe.db.exists("Country", "India"):
		settings.country = "India"
	settings.websites_at_once = settings.websites_at_once or 8
	settings.data_folder = frappe.get_site_path("private", "leadai")
	settings.flags.ignore_permissions = True
	settings.save()
	frappe.db.commit()


def before_uninstall():
	"""Remove the Lead custom fields; Leads themselves stay."""
	for name in frappe.get_all("Custom Field", {"dt": "Lead", "module": "LeadAI"}, pluck="name"):
		frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
	frappe.clear_cache(doctype="Lead")
