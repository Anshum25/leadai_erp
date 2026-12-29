# Copyright (c) 2026, Anshum25 and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from leadai_erp.engine import mailbox

RESTART = ("email_id", "login_name", "provider", "imap_host", "folder")  # another mailbox or folder: read it from the start


class LeadAIMailAccount(Document):
	def validate(self):
		self.email_id = (self.email_id or "").strip().lower()
		self.folder = (self.folder or "").strip() or "INBOX"
		self.login_name = (self.login_name or "").strip() or None
		self.days = min(max(int(self.days or 30), 1), 365)
		if self.provider != "Other":
			self.imap_host = mailbox.SERVERS[self.provider]
		self.imap_host = (self.imap_host or "").strip().lower()
		if not self.imap_host:
			frappe.throw(_("Enter the IMAP server of your mail provider"))
		owner = self.owner or frappe.session.user
		if frappe.db.exists("LeadAI Mail Account", {"email_id": self.email_id, "owner": owner, "name": ["!=", self.name or ""]}):
			frappe.throw(_("{0} is already connected").format(self.email_id))

		moved = self.is_new() or any(self.has_value_changed(f) for f in RESTART)
		if moved:
			self.last_uid = self.uid_validity = None
		if self.enabled and (moved or self.status != "Connected" or self.new_password()):
			self.test_connection()

	def new_password(self):
		"""The password typed in this save, or None when the saved one is unchanged."""
		return self.password if self.password and set(self.password) != {"*"} else None

	def test_connection(self):
		"""Saving proves that the mailbox opens, so a wrong password shows at once."""
		password = self.new_password() or self.get_password("password", raise_exception=False) or ""
		if self.imap_host == "imap.gmail.com":
			password = "".join(password.split())  # Google shows app passwords in groups of four
			if self.new_password():
				self.password = password
		try:
			box = mailbox.connect(self.imap_host, self.login_name or self.email_id, password)
			try:
				mailbox.open_folder(box, self.folder)
			finally:
				mailbox.close(box)
		except mailbox.LoginFailed as e:
			frappe.throw(_("The mail server did not accept this login. Use an app password, not your normal password.")
						 + "<br><br>" + frappe.utils.escape_html(str(e)), title=_("Could not connect"))
		except mailbox.MailError as e:
			frappe.throw(frappe.utils.escape_html(str(e)), title=_("Could not connect"))
		self.status, self.last_error = "Connected", None

	def on_trash(self):
		"""The found mails go with the mailbox. Leads already made in ERPNext stay."""
		frappe.db.delete("LeadAI Mail Lead", {"account": self.name})
