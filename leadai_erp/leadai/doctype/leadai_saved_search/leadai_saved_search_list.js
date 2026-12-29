frappe.listview_settings["LeadAI Saved Search"] = {
	hide_name_column: true,
	add_fields: ["state", "city", "area", "industry", "keyword"],
	onload(listview) {
		listview.page.set_title(__("LeadAI Search Result"));
	},
	button: {
		show: () => true,
		get_label: () => __("Show companies"),
		get_description: (doc) => doc.title,
		action: (doc) => frappe.set_route("leadai-finder", doc.name),
	},
};
