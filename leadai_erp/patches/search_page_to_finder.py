"""The LeadAI Search page is gone (LeadAI Finder replaces it); name the filters saved so far."""

import frappe

from leadai_erp.leadai.finder import SAVED, filter_title


def execute():
	if frappe.db.exists("Page", "leadai-search"):
		frappe.delete_doc("Page", "leadai-search", force=True, ignore_permissions=True)
	for s in frappe.get_all(SAVED, ["name", "industry", "keyword", "area", "city", "owner", "title"]):
		if not s.title:
			frappe.db.set_value(SAVED, s.name, {"title": filter_title([s.industry] if s.industry else [], s.keyword, s.area, s.city),
												"searched_by": s.owner}, update_modified=False)
