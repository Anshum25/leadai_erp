"""Leads from the user's own mail: check connected mailboxes and show the enquiries found.

Every mailbox belongs to the user who connected it, and only that user sees what was found in it.
Only mails that look like an enquiry are saved; all other mail is read, judged and forgotten.
"""

import frappe
from frappe import _
from frappe.utils import cint, convert_utc_to_system_timezone, escape_html, now_datetime

from .api import as_list
from .leads import LeadIndex, digits

ACCOUNT, MAIL_LEAD = "LeadAI Mail Account", "LeadAI Mail Lead"
SOURCE = "LeadAI Mail"
CHECK_TIMEOUT = 1500
MAX_SHOWN = 1000


def my_accounts(**filters):
	return frappe.get_all(ACCOUNT, {"owner": frappe.session.user, **filters},
						  ["name", "email_id", "enabled", "status", "last_checked", "last_error"], order_by="creation asc")


def running_key(account):
	return f"leadai-mail-running:{account}"


# ---------- checking (background) ----------

def check_all():
	"""Every 15 minutes. A mailbox whose login failed waits until its owner saves it again."""
	for name in frappe.get_all(ACCOUNT, {"enabled": 1, "status": ["!=", "Login failed"]}, pluck="name"):
		start_check(name)


def start_check(account):
	if frappe.cache.get_value(running_key(account)):
		return
	frappe.cache.set_value(running_key(account), 1, expires_in_sec=CHECK_TIMEOUT)
	try:
		frappe.enqueue("leadai_erp.leadai.mail.check_account", queue="long", timeout=CHECK_TIMEOUT, account=account)
	except Exception:
		frappe.cache.delete_value(running_key(account))
		raise


def check_account(account):
	from leadai_erp.engine import mailbox

	try:
		if not frappe.db.exists(ACCOUNT, account):
			return
		doc = frappe.get_doc(ACCOUNT, account)
		frappe.set_user(doc.owner)  # what is found belongs to the mailbox's owner
		try:
			read_mailbox(doc)
			state = {"status": "Connected", "last_error": None, "last_checked": now_datetime()}
		except mailbox.LoginFailed as e:
			frappe.db.rollback()
			state = {"status": "Login failed", "last_error": str(e)[:300]}
		except (mailbox.MailError, OSError, mailbox.imaplib.IMAP4.error) as e:
			frappe.db.rollback()
			state = {"status": "Not reachable", "last_error": str(e)[:300]}
		except Exception as e:
			frappe.db.rollback()
			state = {"last_error": _("Something went wrong: {0}").format(type(e).__name__)}
			frappe.log_error(title="LeadAI: mail check failed", message=frappe.get_traceback())
		frappe.db.set_value(ACCOUNT, account, state, update_modified=False)
		frappe.db.commit()
	finally:
		frappe.cache.delete_value(running_key(account))


def read_mailbox(doc):
	from leadai_erp.engine import maillead, mailbox

	box = mailbox.connect(doc.imap_host, doc.login_name or doc.email_id, doc.get_password("password"))
	try:
		version = mailbox.open_folder(box, doc.folder)
		last = cint(doc.last_uid) if version == (doc.uid_validity or "") else 0
		uids = mailbox.new_uids(box, last, cint(doc.days) or 30)
		done = last
		for batch in mailbox.fetch(box, uids):
			for uid, raw in batch:
				try:
					found = maillead.find_lead(maillead.parse(raw), doc.email_id)
				except Exception:  # one odd mail must not stop the mailbox
					found = None
					frappe.log_error(title="LeadAI: a mail could not be read", message=frappe.get_traceback())
				if found:
					save_found(doc.name, found)
				done = max(done, uid)
			# saved with each batch, so a break continues from here
			frappe.db.set_value(ACCOUNT, doc.name, {"last_uid": str(done), "uid_validity": version}, update_modified=False)
			frappe.db.commit()
	finally:
		mailbox.close(box)


def save_found(account, found):
	"""One row per enquiry mail, so two enquiries from one person are both shown."""
	if frappe.db.exists(MAIL_LEAD, {"account": account, "mail_id": found["id"]}):
		return  # seen before (the folder was read again)
	key = found["email"] or digits(found["phones"][0])
	when = convert_utc_to_system_timezone(found["date"]).replace(tzinfo=None) if found["date"] else now_datetime()
	sender = {"account": account, "sender_key": key}
	old = frappe.db.exists(MAIL_LEAD, {**sender, "mail_id": ["is", "not set"], "received_on": when})
	if old:  # saved by the first version, which kept no mail ID
		frappe.db.set_value(MAIL_LEAD, old, "mail_id", found["id"], update_modified=False)
		return
	ignored = frappe.db.exists(MAIL_LEAD, {**sender, "status": "Ignored"})
	frappe.get_doc({
		"doctype": MAIL_LEAD, **sender, "mail_id": found["id"], "status": "Ignored" if ignored else "New",
		"person": found["name"][:140], "company_name": found["company"], "email_id": found["email"], "phones": "\n".join(found["phones"]),
		"website": found["website"], "city": found["city"], "subject": found["subject"], "mail_text": found["text"], "received_on": when,
		"strength": found["strength"], "source": found["source"], "reasons": "\n".join(found["reasons"]),
	}).insert(ignore_permissions=True)


# ---------- page ----------

def existing_lead(index, row):
	"""An ERPNext Lead for this person: by phone, email or company website."""
	return index.find(frappe._dict(company_key=None, website=row.website, site_status="ok", phones=row.phones, emails=row.email_id))[0]


@frappe.whitelist()
def overview(status="New"):
	"""The current user's mailboxes and the leads found in them."""
	frappe.has_permission(MAIL_LEAD, "read", throw=True)
	accounts = my_accounts()
	for a in accounts:
		a.checking = bool(frappe.cache.get_value(running_key(a.name)))
	names = [a.name for a in accounts]
	if not names:
		return {"accounts": [], "rows": [], "counts": {}}
	mine = {"account": ["in", names]}
	counts = {s: frappe.db.count(MAIL_LEAD, {**mine, "status": s}) for s in ("New", "Added", "Ignored")}
	if status in counts:
		mine["status"] = status
	rows = frappe.get_all(MAIL_LEAD, mine, ["name", "account", "person", "company_name", "email_id", "phones", "website", "city", "status",
											"strength", "source", "reasons", "received_on", "subject", "mail_text"],
						  order_by="received_on desc", limit_page_length=MAX_SHOWN)
	index = LeadIndex()
	for r in rows:
		r.lead = existing_lead(index, r)
		r.received_on = str(r.received_on or "")[:19]
	return {"accounts": accounts, "rows": rows, "counts": counts}


@frappe.whitelist()
def check_now():
	"""Check the current user's mailboxes in the background."""
	frappe.has_permission(MAIL_LEAD, "read", throw=True)
	accounts = [a for a in my_accounts(enabled=1) if a.status != "Login failed"]
	for a in accounts:
		start_check(a.name)
	return len(accounts)


def my_rows(names):
	mine = [a.name for a in my_accounts()]
	names = [str(n) for n in as_list(names)][:200]
	return frappe.get_all(MAIL_LEAD, {"name": ["in", names], "account": ["in", mine]}, pluck="name") if mine and names else []


@frappe.whitelist()
def set_status(names, status):
	"""Ignore a sender, or bring them back."""
	frappe.has_permission(MAIL_LEAD, "write", throw=True)
	if status not in ("New", "Ignored"):
		frappe.throw(_("Unknown status"))
	names = my_rows(names)
	for n in names:  # all mails of the sender move together, except those already added
		row = frappe.db.get_value(MAIL_LEAD, n, ["account", "sender_key"], as_dict=True)
		for same in frappe.get_all(MAIL_LEAD, {"account": row.account, "sender_key": row.sender_key, "status": ["!=", "Added"]}, pluck="name"):
			frappe.db.set_value(MAIL_LEAD, same, "status", status)
	return len(names)


def lead_values(row, settings):
	parts = (row.person or "").split()
	phones = (row.phones or "").splitlines()
	source = SOURCE if source_exists() else settings.lead_source
	values = {
		"first_name": parts[0] if parts else None, "last_name": " ".join(parts[1:]) or None, "company_name": row.company_name,
		"email_id": row.email_id, "mobile_no": phones[0] if phones else None, "phone": phones[1] if len(phones) > 1 else None,
		"website": row.website, "city": row.city, "source": source, "utm_source": source,
	}
	if phones and phones[0].startswith("+91"):
		values["country"] = settings.country
	if not (values["first_name"] or values["company_name"] or values["email_id"]):
		values["first_name"] = phones[0] if phones else None  # ERPNext needs a name
	meta = frappe.get_meta("Lead")
	return {k: v for k, v in values.items() if v and meta.get_field(k)}


def source_exists():
	from leadai_erp.install import source_doctype

	dt = source_doctype()
	return bool(dt and frappe.db.exists(dt, SOURCE))


@frappe.whitelist()
def add_leads(names):
	"""Create a Lead for each ticked row, or fill the empty fields of the Lead that already exists."""
	frappe.has_permission("Lead", "create", throw=True)
	settings = frappe.get_single("LeadAI Settings")
	index = LeadIndex()
	result = {"created": 0, "updated": 0, "failed": 0, "errors": []}
	for name in my_rows(names):
		row = frappe.get_doc(MAIL_LEAD, name)
		values = lead_values(row, settings)
		match = existing_lead(index, row)
		try:
			if match:
				lead = frappe.get_doc("Lead", match)
				empty = {k: v for k, v in values.items() if not lead.get(k)}
				if lead.get("first_name"):
					empty.pop("last_name", None)  # do not mix two names
				if empty:
					lead.update(empty)
					lead.save()
			else:
				lead = frappe.get_doc({"doctype": "Lead", **values})
				lead.insert()
			if row.status != "Added" or row.lead != lead.name:  # the requirement, for the salesperson
				lead.add_comment("Comment", "<b>{0}</b> ({1}, {2})<br>{3}<br><br>{4}".format(
					_("Enquiry by mail"), escape_html(row.source or ""), str(row.received_on or "")[:16], escape_html(row.subject or ""),
					escape_html(row.mail_text or "").replace("\n", "<br>")))
			row.db_set({"status": "Added", "lead": lead.name})
			frappe.db.commit()
			index.add(lead.name, lead.as_dict())
			result["updated" if match else "created"] += 1
		except Exception as e:
			frappe.db.rollback()
			result["failed"] += 1
			result["errors"].append(f"{row.person or row.company_name or row.email_id}: {e}"[:300])
			frappe.log_error(title="LeadAI: could not create Lead from mail", message=frappe.get_traceback())
	return result
