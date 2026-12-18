frappe.ui.form.on("LeadAI Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Download company register"), async () => {
			if (frm.is_dirty()) await frm.save();
			const states = await frappe.xcall("leadai_erp.leadai.api.get_states");
			frappe.prompt(
				{ fieldname: "state", fieldtype: "Select", label: __("State"), options: states, reqd: 1, default: "Gujarat" },
				async (v) => {
					await frappe.xcall("leadai_erp.leadai.api.update_register", { state: v.state });
					frappe.show_alert({ message: __("Downloading the register for {0}. This takes a few minutes.", [v.state]), indicator: "blue" });
				},
				__("Government company register (MCA)"),
				__("Download")
			);
		});
		frappe.realtime.off("leadai_register_progress");
		frappe.realtime.on("leadai_register_progress", (d) => {
			frappe.show_progress(__("Company register: {0}", [d.state]), d.done, d.total, __("{0} of {1} companies", [d.done, d.total]), true);
			if (d.done >= d.total) setTimeout(() => frm.reload_doc(), 4000);
		});
	},
});
