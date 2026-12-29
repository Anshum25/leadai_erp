"""Set up Lead custom fields, the "LeadAI" UTM Source and default settings.

Runs after install and after every migrate; safe to run again.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CALL_RESULTS = "\nNot called\nConnected - right company\nWrong number\nNot reachable\nSwitched off"
GST_SLABS = ("\nRs. 0 to 40 lakhs\nRs. 40 lakhs to 1.5 Cr.\nRs. 1.5 Cr. to 5 Cr.\nRs. 5 Cr. to 25 Cr.\nRs. 25 Cr. to 100 Cr."
             "\nRs. 100 Cr. to 500 Cr.\nRs. 500 Cr. and above")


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
		dict(fieldname="leadai_trust", fieldtype="Select", label="Trust", options="\nFound\nLikely\nVerified\nConfirmed\nClosed",
			 read_only=1, in_standard_filter=1),
		dict(fieldname="leadai_trust_reasons", fieldtype="Small Text", label="Why", read_only=1),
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
		dict(fieldname="leadai_call_number", fieldtype="Data", label="Number called", no_copy=1),
		dict(fieldname="leadai_call_date", fieldtype="Date", label="Call date", no_copy=1),
		dict(fieldname="leadai_size_section", fieldtype="Section Break", label="LeadAI: company size", collapsible=1),
		dict(fieldname="leadai_established", fieldtype="Data", label="Established"),
		dict(fieldname="leadai_employees", fieldtype="Data", label="Employees (found)"),
		dict(fieldname="leadai_turnover", fieldtype="Data", label="Turnover (found)"),
		dict(fieldname="leadai_size_estimate", fieldtype="Data", label="Size estimate (building)", read_only=1),
		dict(fieldname="leadai_size_column", fieldtype="Column Break"),
		dict(fieldname="leadai_mca_cin", fieldtype="Data", label="CIN (MCA)", read_only=1),
		dict(fieldname="leadai_mca_status", fieldtype="Data", label="Register status (MCA)", read_only=1),
		dict(fieldname="leadai_paid_capital", fieldtype="Data", label="Paid-up capital (MCA)", read_only=1),
		dict(fieldname="leadai_size_column_2", fieldtype="Column Break"),
		dict(fieldname="leadai_gst_turnover", fieldtype="Select", label="GST turnover slab", options=GST_SLABS,
			 description="From the GST portal's taxpayer search (services.gst.gov.in): enter what it shows."),
		dict(fieldname="leadai_pf_employees", fieldtype="Int", label="Employees with PF",
			 description="From EPFO establishment search: employees in the latest monthly return."),
		dict(fieldname="leadai_size_checked_on", fieldtype="Date", label="Checked on"),
	]
	for df in fields:
		df["insert_after"] = after
		df["module"] = "LeadAI"
		after = df["fieldname"]
	return fields


def source_doctype():
	"""Where Lead's source points: "UTM Source" on ERPNext 15+, "Lead Source" before."""
	for f in frappe.get_meta("Lead").fields:
		if f.fieldname in ("utm_source", "source") and f.fieldtype == "Link" and f.options:
			return f.options
	return None


def add_source(name):
	dt = source_doctype()
	if not dt or not frappe.db.exists("DocType", dt) or frappe.db.exists(dt, name):
		return
	try:
		frappe.get_doc({"doctype": dt, "name": name, "source_name": name}).insert(ignore_permissions=True)
	except Exception:  # a missing source must never stop the install
		frappe.log_error(title="LeadAI: could not add the LeadAI source", message=frappe.get_traceback())


def after_install():
	meta = frappe.get_meta("Lead")
	if meta.get_field("leadai_section"):
		after = frappe.db.get_value("Custom Field", {"dt": "Lead", "fieldname": "leadai_section"}, "insert_after")
	else:
		after = meta.fields[-1].fieldname  # put the LeadAI section at the end of the form
	create_custom_fields({"Lead": lead_fields(after)}, update=True)

	add_source("LeadAI")
	add_source("LeadAI Mail")  # Leads found in connected mailboxes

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
