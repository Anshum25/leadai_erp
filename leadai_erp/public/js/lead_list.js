frappe.listview_settings["Lead"] = frappe.listview_settings["Lead"] || {};
(function (settings) {
	const onload = settings.onload;
	settings.onload = function (listview) {
		if (onload) onload.call(this, listview);
		listview.page.add_inner_button(__("Find with LeadAI"), () => frappe.set_route("leadai-search"));
	};
})(frappe.listview_settings["Lead"]);
