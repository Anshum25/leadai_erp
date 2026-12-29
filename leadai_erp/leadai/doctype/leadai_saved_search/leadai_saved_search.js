frappe.ui.form.on("LeadAI Saved Search", {
	refresh(frm) {
		frm.disable_save();
		frm.page.set_primary_action(__("Show companies"), () => frappe.set_route("leadai-finder", frm.doc.name));
	},
});
