const LEADAI_MAIL_HELP = {
	gmail: __("Gmail needs an <b>app password</b>, not your normal password:")
		+ "<ol><li>" + __("Turn on 2-Step Verification in your Google Account.")
		+ '</li><li>' + __("Open {0} and create a password named LeadAI.", ['<a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">myaccount.google.com/apppasswords</a>'])
		+ "</li><li>" + __("Paste the 16 letters in App password and save.") + "</li></ol>"
		+ __("If Google says it is not available, your company's Google Workspace admin has switched it off."),
	zoho: __("Turn on <b>IMAP Access</b> in Zoho Mail settings. If two-factor sign-in is on, create an app password in your Zoho account security page and use it here."),
	yahoo: __("Yahoo needs an <b>app password</b>: create one under Account security, then paste it here."),
	other: __("Use the mailbox password, or an app password if your provider offers one.")
		+ "<br>" + __("Outlook, Hotmail and Microsoft 365 mailboxes cannot be connected: Microsoft no longer accepts passwords for this."),
};

frappe.ui.form.on("LeadAI Mail Account", {
	refresh(frm) {
		frm.trigger("provider");
		if (frm.is_new()) return;
		frm.add_custom_button(__("Mail Leads"), () => frappe.set_route("leadai-mail"));
		if (frm.doc.enabled) frm.add_custom_button(__("Check now"), async () => {
			await frappe.xcall("leadai_erp.leadai.mail.check_now");
			frappe.set_route("leadai-mail");
		});
	},
	provider(frm) {
		const p = frm.doc.provider || "";
		const help = p.startsWith("Gmail") ? "gmail" : p.startsWith("Zoho") ? "zoho" : p.startsWith("Yahoo") ? "yahoo" : "other";
		frm.fields_dict.help.$wrapper.html(`<div class="text-muted small" style="line-height:1.6">${LEADAI_MAIL_HELP[help]}
			<p style="margin-top:8px">${__("LeadAI only reads: it never sends, deletes or marks mail as read. Only you can see the leads found in your mailbox.")}</p></div>`);
		if (p === "Other") frm.set_df_property("advanced_section", "collapsible", 0);
	},
	after_save(frm) {
		if (frm.doc.enabled && !frm.doc.last_checked) {
			frappe.show_alert({ message: __("Connected. Looking for leads in your mail…"), indicator: "green" });
			frappe.xcall("leadai_erp.leadai.mail.check_now").then(() => frappe.set_route("leadai-mail"));
		}
	},
});
