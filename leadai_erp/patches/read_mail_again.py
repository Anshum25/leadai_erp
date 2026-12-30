"""Mail Leads now shows every enquiry mail and misses fewer: read the last days of each mailbox once more."""

import frappe


def execute():
	for name in frappe.get_all("LeadAI Mail Account", pluck="name"):
		frappe.db.set_value("LeadAI Mail Account", name, "last_uid", None, update_modified=False)
