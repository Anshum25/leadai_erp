frappe.pages["leadai-mail"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Mail Leads"), single_column: true });
	wrapper.mail = new LeadAIMail(page);
};
frappe.pages["leadai-mail"].on_page_show = function (wrapper) {
	if (wrapper.mail) wrapper.mail.load();
};

(() => {
const API = "leadai_erp.leadai.mail.";
const esc = (s) =>
	String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const TABS = { New: __("New"), Added: __("In ERPNext"), Ignored: __("Ignored") };

window.LeadAIMail = class LeadAIMail {
	constructor(page) {
		this.status = "New";
		this.rows = [];
		this.accounts = [];
		this.ticked = new Set();
		this.open = new Set();
		this.req = 0;
		this.$ = $(`<div class="lamail">
			<div class="lm-boxes"></div>
			<div class="lm-bar">
				<div class="lm-tabs" role="tablist"></div>
				<input type="search" class="form-control input-xs lm-q" placeholder="${__("Search name, company, phone or text")}">
				<label class="lm-strong"><input type="checkbox"> ${__("Strong only")}</label>
				<span class="lm-actions">
					<button type="button" class="btn btn-default btn-xs lm-ignore"></button>
					<button type="button" class="btn btn-primary btn-xs lm-add"></button>
				</span>
			</div>
			<div class="lm-wrap"></div>
		</div>`).appendTo(page.main);
		page.set_primary_action(__("Check now"), () => this.check(), "refresh");
		page.add_menu_item(__("Mail Settings"), () => frappe.set_route("List", "LeadAI Mail Account"));

		this.$.on("click", ".lm-connect", () => frappe.new_doc("LeadAI Mail Account"));
		this.$.on("click", "[data-box]", (e) => { e.preventDefault(); frappe.set_route("Form", "LeadAI Mail Account", e.currentTarget.dataset.box); });
		this.$.on("click", "[data-tab]", (e) => { this.status = e.currentTarget.dataset.tab; this.ticked.clear(); this.load(); });
		this.$.find(".lm-q").on("input", () => this.draw());
		this.$.find(".lm-strong input").on("change", () => this.draw());
		this.$.on("change", ".lm-all", (e) => {
			for (const r of this.shown()) e.target.checked ? this.ticked.add(r.name) : this.ticked.delete(r.name);
			this.draw();
		});
		this.$.on("change", "[data-tick]", (e) => {
			e.target.checked ? this.ticked.add(e.target.dataset.tick) : this.ticked.delete(e.target.dataset.tick);
			this.buttons();
		});
		this.$.on("click", "[data-open]", (e) => {
			const n = e.currentTarget.dataset.open;
			this.open.has(n) ? this.open.delete(n) : this.open.add(n);
			this.draw();
		});
		this.$.find(".lm-ignore").on("click", () => this.ignore());
		this.$.find(".lm-add").on("click", () => this.add());
	}

	call(method, args, freeze) {
		return frappe.call({ method: API + method, args, freeze: !!freeze, freeze_message: freeze }).then((r) => r.message);
	}

	async load() {
		clearTimeout(this._t);
		const me = ++this.req;
		let d;
		try { d = await this.call("overview", { status: this.status }); }
		catch (e) { return; }
		if (me !== this.req) return;
		this.accounts = d.accounts; this.rows = d.rows; this.counts = d.counts;
		const here = new Set(this.rows.map((r) => r.name));
		for (const n of this.ticked) if (!here.has(n)) this.ticked.delete(n);
		this.drawBoxes();
		this.draw();
		// keep looking only while a check runs and the page is on screen
		if (this.accounts.some((a) => a.checking)) this._t = setTimeout(() => this.$.is(":visible") && this.load(), 3000);
	}

	async check() {
		if (!this.accounts.length) { frappe.new_doc("LeadAI Mail Account"); return; }
		const n = await this.call("check_now");
		if (!n) frappe.show_alert({ message: __("No mailbox can be checked. Open Mail Settings."), indicator: "orange" });
		this.load();
	}

	drawBoxes() {
		this.$.find(".lm-bar, .lm-wrap").toggle(!!this.accounts.length);
		if (!this.accounts.length) {
			this.$.find(".lm-boxes").html(`<div class="lm-empty"><h4>${__("Find leads in your own mail")}</h4>
				<p>${__("Connect your mailbox. LeadAI reads new mail every 15 minutes and shows the enquiries here: who asked, for what, and their phone and email.")}</p>
				<button type="button" class="btn btn-primary btn-sm lm-connect">${__("Connect mail")}</button>
				<p class="lm-note">${__("LeadAI only reads. It never sends, deletes or marks mail as read, and only you see your leads.")}</p></div>`);
			return;
		}
		this.$.find(".lm-boxes").html(this.accounts.map((a) => {
			const bad = a.status === "Login failed" || a.last_error;
			const state = a.checking ? __("Checking…") : bad ? (a.status === "Login failed" ? __("Login failed. Enter a new app password.") : a.last_error)
				: !a.enabled ? __("Switched off") : a.last_checked ? __("Checked {0}", [frappe.datetime.prettyDate(a.last_checked)]) : __("Not checked yet");
			return `<span class="lm-box ${bad && !a.checking ? "bad" : ""}"><a href="#" data-box="${esc(a.name)}">${esc(a.email_id)}</a> <span>${esc(state)}</span></span>`;
		}).join("") + `<button type="button" class="btn btn-default btn-xs lm-connect">${__("Connect another")}</button>`);
	}

	shown() {
		const q = this.$.find(".lm-q").val().trim().toLowerCase(), strong = this.$.find(".lm-strong input").prop("checked");
		return this.rows.filter((r) => (!strong || r.strength === "Strong")
			&& (!q || [r.person, r.company_name, r.email_id, r.phones, r.city, r.subject, r.mail_text].join(" ").toLowerCase().includes(q)));
	}

	rowHtml(r) {
		const phones = (r.phones || "").split("\n").filter(Boolean);
		const text = r.mail_text || "", open = this.open.has(r.name);
		const why = (r.reasons || "").split("\n").filter(Boolean).join(" · ");
		return `<tr>
<td><input type="checkbox" data-tick="${esc(r.name)}" ${this.ticked.has(r.name) ? "checked" : ""} aria-label="${__("Tick")}"></td>
<td><strong>${esc(r.person || r.company_name || r.email_id || phones[0])}</strong>
	${r.person && r.company_name ? `<small>${esc(r.company_name)}</small>` : ""}${r.city ? `<small>${esc(r.city)}</small>` : ""}
	${r.lead ? `<small><span class="tag ok">${__("In ERPNext")}</span> <a href="/app/lead/${encodeURIComponent(r.lead)}">${esc(r.lead)}</a></small>` : ""}</td>
<td>${phones.map((p) => `<div><a href="tel:${esc(p.replace(/\s/g, ""))}">${esc(p)}</a></div>`).join("")}
	${r.email_id ? `<div><a href="mailto:${esc(r.email_id)}">${esc(r.email_id)}</a></div>` : ""}</td>
<td><button type="button" class="lm-mail" data-open="${esc(r.name)}" aria-expanded="${open}"><b>${esc(r.subject || __("(no subject)"))}</b>
	<span class="${open ? "full" : ""}">${esc(open ? text : text.replace(/\s+/g, " ").slice(0, 160) + (text.length > 160 ? "…" : ""))}</span></button>
	<small>${esc(why)}</small></td>
<td><span class="tag ${r.strength === "Strong" ? "ok" : ""}">${esc(r.strength === "Strong" ? __("Strong") : __("Possible"))}</span><small>${esc(r.source)}</small></td>
<td>${r.received_on ? esc(frappe.datetime.str_to_user(r.received_on)) : ""}${r.mails > 1 ? `<small>${__("{0} enquiry mails", [r.mails])}</small>` : ""}</td></tr>`;
	}

	draw() {
		if (!this.accounts.length) return;
		this.$.find(".lm-tabs").html(Object.entries(TABS).map(([k, label]) =>
			`<button type="button" role="tab" aria-selected="${k === this.status}" class="${k === this.status ? "on" : ""}" data-tab="${k}">${label} <b>${(this.counts || {})[k] || 0}</b></button>`).join(""));
		const list = this.shown();
		const none = this.rows.length ? __("Nothing matches.") : this.accounts.some((a) => a.checking) ? __("Reading your mail. Leads appear here as they are found…")
			: this.status === "New" ? __("No new leads in your mail.") : __("Nothing here yet.");
		this.$.find(".lm-wrap").html(list.length ? `<table><thead><tr><th><input type="checkbox" class="lm-all" title="${__("Tick all shown")}"></th>
			<th>${__("Who")}</th><th>${__("Contact")}</th><th>${__("What they asked")}</th><th>${__("Match")}</th><th>${__("Last mail")}</th></tr></thead>
			<tbody>${list.map((r) => this.rowHtml(r)).join("")}</tbody></table>` : `<div class="lm-empty">${none}</div>`);
		this.buttons();
	}
	buttons() {
		const n = this.ticked.size, count = n ? ` (${n})` : "";
		this.$.find(".lm-add").text(__("Add to Leads") + count).prop("disabled", !n);
		this.$.find(".lm-ignore").text((this.status === "Ignored" ? __("Move back to New") : __("Ignore")) + count).prop("disabled", !n);
	}

	async ignore() {
		await this.call("set_status", { names: [...this.ticked], status: this.status === "Ignored" ? "New" : "Ignored" });
		this.ticked.clear();
		this.load();
	}
	async add() {
		const r = await this.call("add_leads", { names: [...this.ticked] }, __("Creating Leads…"));
		this.ticked.clear();
		if (r.failed) {
			frappe.msgprint({ title: __("Leads"), indicator: "orange",
				message: __("{0} created, {1} already existed, {2} failed.", [r.created, r.updated, r.failed]) + "<br><br>" + r.errors.map(esc).join("<br>") });
		} else frappe.show_alert({ message: __("{0} Leads created, {1} already existed.", [r.created, r.updated]), indicator: "green" });
		this.load();
	}
};
})();
