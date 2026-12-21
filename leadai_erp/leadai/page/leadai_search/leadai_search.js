frappe.pages["leadai-search"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("LeadAI Search"),
		single_column: true,
	});
	wrapper.leadai = new LeadAISearch(page);
};

const API = "leadai_erp.leadai.api.";
const esc = (s) =>
	String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const href = (u) => (/^https?:\/\//i.test(u || "") ? esc(u) : "#");
const NOTE = { unreachable: __("Website not opening"), mismatch: __("May not be this company's site") };
const TRUST = ["Closed", "Found", "Likely", "Verified", "Confirmed"];
const TRUST_CLASS = { Closed: "bad", Found: "", Likely: "warn", Verified: "ok", Confirmed: "ok strong" };

class LeadAISearch {
	constructor(page) {
		this.page = page;
		this.rows = [];
		this.ticked = new Set();
		this.cats = new Set();
		this.shown = 100;
		this.run = 0;
		this.search = null;
		$(page.wrapper).closest(".page-container").addClass("leadai-page");
		const sec = (key, title, body, open = true) => `<section class="la-sec ${open ? "open" : ""}" data-sec="${key}">
			<button type="button" class="la-sec-h">${title}<span class="la-caret"></span></button>
			<div class="la-sec-b">${body}</div></section>`;
		const tog = (k, label) => `<label class="la-tog"><input type="checkbox" data-f="${k}"><span>${label}</span></label>`;
		this.$ = $(`<div class="leadai">
			<aside class="la-side">
				<div class="la-fhead">
					<span class="la-fcount">${__("No filters")}</span>
					<button type="button" class="btn btn-link btn-xs la-clear">${__("Clear")}</button>
				</div>
				<div class="la-scroll">
					<div class="la-group">${__("Search")}</div>
					${sec("place", __("Location"), `
						<label>${__("State")}</label><select class="form-control input-xs" data-f="state"></select>
						<label>${__("City")}</label><select class="form-control input-xs" data-f="city"></select>
						<label>${__("Area")}</label><select class="form-control input-xs" data-f="area"></select>`)}
					${sec("ind", __("Industry"), `
						<select class="form-control input-xs" data-f="industry"></select>
						<label>${__("Or type your own")}</label>
						<input class="form-control input-xs" data-f="custom" maxlength="100" placeholder="${__("e.g. bearing, pump")}">`)}
					<button type="button" class="btn btn-primary btn-sm la-find">${__("Find companies")}</button>
					<div class="la-group">${__("Refine results")}</div>
					${sec("q", __("Keyword"), `<input type="search" class="form-control input-xs" data-f="q" placeholder="${__("Name, phone, email, product…")}">`)}
					${sec("has", __("Contact details"), tog("fp", __("Has phone")) + tog("fe", __("Has email")) + tog("fc", __("Has contact person"))
						+ tog("fw", __("Has website")) + tog("fn", __("Not in ERPNext yet")))}
					${sec("trust", __("Trust"), `<select class="form-control input-xs" data-f="ft">
							<option value="">${__("Any trust level")}</option>
							<option value="Likely">${__("Likely or better")}</option>
							<option value="Verified">${__("Verified or better")}</option>
							<option value="Confirmed">${__("Confirmed only")}</option>
						</select>
						<label class="la-tog"><input type="checkbox" data-f="fx" checked><span>${__("Hide closed")}</span></label>
						${tog("fr", __("Hide register-only"))}`)}
					${sec("cat", __("Category"), `<input type="search" class="form-control input-xs" data-f="catq" placeholder="${__("Search categories")}">
						<div class="la-cats"><span class="text-muted">${__("Run a search first")}</span></div>`)}
				</div>
			</aside>
			<main class="la-main">
				<div class="la-head">
					<div class="la-title"><span class="la-total">0</span> ${__("companies")} <span class="la-count text-muted"></span></div>
					<div class="la-actions">
						<button type="button" class="btn btn-default btn-xs la-mapbtn">${frappe.utils.icon("map-pin", "sm")} ${__("Map")}</button>
						<button type="button" class="btn btn-default btn-xs la-csv" title="${__("Download CSV")}">${frappe.utils.icon("download", "sm")}</button>
						<button type="button" class="btn btn-primary btn-xs la-leads">${__("Create Leads")}</button>
					</div>
				</div>
				<div class="la-status" role="status">${__("Choose a place and an industry on the left.")}</div>
				<div class="la-pills"></div>
				<div class="la-map" hidden></div>
				<div class="la-wrap"><table>
					<thead><tr><th><input type="checkbox" data-f="all" title="${__("Tick all shown")}"></th><th>${__("Company")}</th><th>${__("Trust")}</th><th>${__("Contact person")}</th><th>${__("Phone")}</th><th>${__("Email")}</th><th>${__("Website")}</th><th>${__("Location")}</th></tr></thead>
					<tbody><tr><td colspan="8" class="la-empty">${__("Results will show here.")}</td></tr></tbody>
				</table>
				<button class="btn btn-default btn-sm la-more" hidden>${__("Show more")}</button></div>
			</main>
		</div>`).appendTo(page.main);

		this.leadBtn = this.$.find(".la-leads").on("click", () => this.createLeads());
		this.$.find(".la-find").on("click", () => this.find());
		this.$.find(".la-csv").on("click", () => this.csv());
		this.$.find(".la-mapbtn").on("click", () => this.toggleMap());
		this.$.find(".la-clear").on("click", () => this.clearFilters());
		this.$.on("click", ".la-sec-h", (e) => $(e.currentTarget).parent().toggleClass("open"));
		page.add_inner_button(__("Check again"), () => this.recheck());
		page.add_menu_item(__("Instant finder"), () => frappe.set_route("leadai-finder"));
		page.add_menu_item(__("Stop search"), () => this.stop());
		page.add_menu_item(__("Past searches"), () => frappe.set_route("List", "LeadAI Search"));
		page.add_menu_item(__("All companies"), () => frappe.set_route("List", "LeadAI Company"));
		page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "LeadAI Settings"));

		this.f("state").on("change", () => this.loadCities());
		this.f("city").on("change", () => this.loadAreas());
		this.f("industry").on("change", () => this.f("custom").val(""));
		this.f("custom").on("keydown", (e) => { if (e.key === "Enter") this.find(); });
		for (const k of ["q", "fe", "fp", "fc", "fw", "fn", "ft", "fx", "fr"]) this.f(k).on("input change", () => this.refilter());
		this.f("catq").on("input", () => this.drawCats());
		this.$.find(".la-cats").on("click", "[data-cat]", (e) => {
			const c = e.currentTarget.dataset.cat;
			this.cats.has(c) ? this.cats.delete(c) : this.cats.add(c);
			this.refilter();
		});
		this.$.find(".la-pills").on("click", "[data-pill]", (e) => this.dropPill(e.currentTarget.dataset.pill));
		this.f("all").on("change", (e) => {
			for (const r of this.filtered().slice(0, this.shown)) e.target.checked ? this.ticked.add(r.company) : this.ticked.delete(r.company);
			this.draw();
		});
		this.$.find("tbody").on("change", "input[data-c]", (e) => {
			const c = e.target.dataset.c;
			e.target.checked ? this.ticked.add(c) : this.ticked.delete(c);
			this.updateLeadBtn();
		});
		this.$.find(".la-more").on("click", () => { this.shown += 200; this.draw(); });
		this.updateLeadBtn();
		this.init();
	}

	refilter() { this.shown = 100; this.draw(); this.pins(); }

	autoFind() {
		clearTimeout(this._auto);
		this._auto = setTimeout(() => { if (this.f("city").val() && (this.f("industry").val() || this.f("custom").val())) this.find(); }, 700);
	}

	activeFilters() {
		const out = [];
		const q = (this.f("q").val() || "").trim();
		if (q) out.push(["q", __("Keyword: {0}", [q])]);
		const names = { fp: __("Has phone"), fe: __("Has email"), fc: __("Has contact person"), fw: __("Has website"), fn: __("Not in ERPNext yet") };
		for (const k in names) if (this.f(k).prop("checked")) out.push([k, names[k]]);
		if (this.f("ft").val()) out.push(["ft", this.f("ft").find("option:selected").text()]);
		if (this.f("fr").prop("checked")) out.push(["fr", __("Hide register-only")]);
		for (const c of this.cats) out.push(["cat:" + c, c]);
		return out;
	}
	dropPill(key) {
		if (key === "q") this.f("q").val("");
		else if (key === "ft") this.f("ft").val("");
		else if (key.startsWith("cat:")) this.cats.delete(key.slice(4));
		else this.f(key).prop("checked", false);
		this.refilter();
	}
	clearFilters() {
		this.f("q").val("");
		for (const k of ["fe", "fp", "fc", "fw", "fn", "fr"]) this.f(k).prop("checked", false);
		this.f("ft").val("");
		this.cats.clear();
		this.refilter();
	}
	drawFilters() {
		const act = this.activeFilters();
		this.$.find(".la-fcount").text(act.length ? __("{0} filter(s)", [act.length]) : __("No filters"));
		this.$.find(".la-clear").prop("hidden", !act.length);
		this.$.find(".la-pills").html(act.map(([k, label]) =>
			`<span class="la-pill">${esc(label)}<button type="button" data-pill="${esc(k)}" title="${__("Remove")}">×</button></span>`).join(""));
		this.drawCats();
	}
	drawCats() {
		const counts = {};
		for (const r of this.rows) if (r && r.category) counts[r.category] = (counts[r.category] || 0) + 1;
		const q = (this.f("catq").val() || "").trim().toLowerCase();
		const list = Object.entries(counts).filter(([c]) => !q || c.toLowerCase().includes(q) || this.cats.has(c))
			.sort((a, b) => this.cats.has(b[0]) - this.cats.has(a[0]) || b[1] - a[1]).slice(0, 40);
		this.$.find(".la-cats").html(list.map(([c, n]) =>
			`<button type="button" class="la-cat ${this.cats.has(c) ? "on" : ""}" data-cat="${esc(c)}"><span>${esc(c)}</span><b>${n}</b></button>`).join("")
			|| `<span class="text-muted">${this.rows.length ? __("No categories match") : __("Run a search first")}</span>`);
	}

	toggleMap() {
		const $m = this.$.find(".la-map");
		$m.prop("hidden", !$m.prop("hidden"));
		this.$.find(".la-mapbtn").toggleClass("active", !$m.prop("hidden"));
		if (!$m.prop("hidden")) this.pins(true);
	}

	f(name) { return this.$.find(`[data-f="${name}"]`); }
	say(text, err) { this.$.find(".la-status").text(text).toggleClass("err", !!err); }
	fill($el, list, first) {
		$el.html((first !== undefined ? `<option value="">${esc(first)}</option>` : "") + list.map((x) => `<option>${esc(x)}</option>`).join(""));
	}
	fillAreas(list, first) {
		const estates = list.filter((a) => a.estate), places = list.filter((a) => !a.estate);
		const opts = (l) => l.map((a) => `<option>${esc(a.label)}</option>`).join("");
		this.f("area").html(`<option value="">${esc(first)}</option>`
			+ (estates.length ? `<optgroup label="${__("Industrial estates")}">${opts(estates)}</optgroup>` : "")
			+ (places.length ? `<optgroup label="${__("Localities")}">${opts(places)}</optgroup>` : ""));
	}
	call(method, args) {
		return frappe.call({ method: API + method, args }).then((r) => r.message);
	}

	async init() {
		this.opt = await this.call("get_options");
		this.fill(this.f("state"), Object.keys(this.opt.states));
		this.fill(this.f("industry"), this.opt.industries);
		const last = localStorage.getItem("leadai_last_search");
		this.f("state").val("Gujarat");
		this.loadCities("Ahmedabad");
		if (last) this.follow(last, true);
	}
	loadCities(pick) {
		this.fill(this.f("city"), this.opt.states[this.f("state").val()] || []);
		if (pick) this.f("city").val(pick);
		this.loadAreas();
	}
	async loadAreas(pick) {
		const state = this.f("state").val(), city = this.f("city").val();
		this.fill(this.f("area"), [], __("Whole city (loading areas…)"));
		let list = [], label = __("Whole city");
		try { list = await frappe.call({ method: API + "get_areas", args: { state, city }, freeze: false }).then((r) => r.message || []); }
		catch (e) { label = __("Whole city (areas unavailable)"); }
		if (state === this.f("state").val() && city === this.f("city").val()) {
			this.fillAreas(list, label);
			if (pick) this.f("area").val(pick);
		}
	}

	async find() {
		const args = { state: this.f("state").val(), city: this.f("city").val(), area: this.f("area").val(),
			industry: this.f("industry").val(), custom_words: this.f("custom").val() };
		if (!args.city || !(args.industry || args.custom_words)) { this.say(__("Pick a city and an industry first."), true); return; }
		clearTimeout(this._auto);
		if (this.search && this.running) this.call("stop_search", { search: this.search }).catch(() => {});
		this.say(__("Starting search…"));
		const name = await this.call("start_search", args);
		this.follow(name, false);
	}

	async follow(name, resuming) {
		const me = ++this.run;
		this.search = name;
		localStorage.setItem("leadai_last_search", name);
		this.rows = []; this.ticked.clear(); this.cats.clear(); this.shown = 100;
		this.running = true;
		this.draw();
		let since = -1, sawSizes = false;
		try {
			while (me === this.run) {
				const d = await this.call("get_progress", { search: name, since });
				if (since < 0 && resuming) {
					this.f("state").val(d.search.state); this.loadCities(d.search.city);
					if (d.search.industry) this.f("industry").val(d.search.industry);
					this.f("custom").val(d.search.custom_words || "");
				}
				if (d.status === "Failed") { this.say(__("Search failed: {0}", [d.error || ""]), true); break; }
				for (const r of d.rows) this.rows[r.i] = r;
				const first = since < 0 && this.rows.length;
				since = d.since;
				if (first) this.pins(true);
				if (d.rows.length) this.draw();
				if (d.status === "Queued") this.say(__("Waiting for a free worker…"));
				else if (d.status === "Finding") this.say(__("Finding companies. The first search in a city takes about 30 seconds."));
				else if (d.status === "Checking websites") this.say(__("Found {0} companies. Checking websites for emails, contact names and company size: {1} of {2}.", [d.total, d.done, d.total]));
				else if (d.status === "Measuring buildings" && (sawSizes = true)) this.say(__("Websites checked. Estimating company size from building outlines (the first time for a city takes a few minutes)…"));
				else {
					if (d.status === "Done" && sawSizes) {  // building sizes were added after the websites: load them
						const all = await this.call("get_progress", { search: name, since: -1 });
						for (const r of all.rows) this.rows[r.i] = r;
						this.draw();
					}
					const n = (k) => this.rows.filter(k).length;
					this.say(this.rows.length
						? __("{0} companies: {1} with phone, {2} with email, {3} with website, {4} with contact person, {5} already in ERPNext.",
							[this.rows.length, n((r) => r.phones.length), n((r) => r.emails.length), n((r) => r.website), n((r) => r.contact), n((r) => r.lead)])
							+ " " + __("{0} Verified or Confirmed, {1} closed.", [n((r) => ["Verified", "Confirmed"].includes(r.trust)), n((r) => r.trust === "Closed")])
							+ (d.status === "Stopped" ? " " + __("(stopped)") : "")
							+ (d.note ? " " + d.note : "")
						: __("No companies found. Try the whole city or a different industry word."));
					break;
				}
				await new Promise((res) => setTimeout(res, 1500));
			}
		} catch (e) {
			if (me === this.run) this.say(__("Could not load this search."), true);
		}
		if (me === this.run) this.running = false;
	}

	async stop() {
		if (this.search) { await this.call("stop_search", { search: this.search }); this.say(__("Stopping…")); }
	}

	filtered() {
		const q = (this.f("q").val() || "").trim().toLowerCase();
		const on = (k) => this.f(k).prop("checked");
		const ft = TRUST.indexOf(this.f("ft").val()), fx = on("fx"), fr = on("fr");
		const fe = on("fe"), fp = on("fp"), fc = on("fc"), fw = on("fw"), fn = on("fn"), cats = this.cats;
		return this.rows.filter((r) => r && (!fe || r.emails.length) && (!fp || r.phones.length) && (!fc || r.contact) && (!fw || r.website)
			&& (!fn || !r.lead) && (!cats.size || cats.has(r.category))
			&& (ft < 0 || TRUST.indexOf(r.trust) >= ft) && (!fx || r.trust !== "Closed") && (!fr || !r.registered_only)
			&& (!q || [r.name, r.contact, r.address, r.category, ...r.emails, ...r.phones, ...r.also_known_as, ...r.products, ...r.related].join(" ").toLowerCase().includes(q)));
	}

	phoneHtml(p, i) {
		const tags = [
			i.type && !["Other", "Unknown"].includes(i.type) ? `<span class="tag">${esc(i.type)}</span>` : "",
			i.on_site ? `<span class="tag ok">${__("On website")}</span>` : "",
			i.listings > 1 ? `<span class="tag">${__("{0} listings", [i.listings])}</span>` : "",
			i.shared ? `<span class="tag warn">${__("Shared by many businesses")}</span>` : "",
			i.call === "Connected - right company" ? `<span class="tag ok strong">${__("Call: right company")}</span>`
				: i.call ? `<span class="tag bad">${__("Call: {0}", [__(i.call)])}</span>` : "",
		].join(" ");
		return `<div class="ph"><a href="tel:${esc(p.replace(/\s/g, ""))}">${esc(p)}</a> ${tags}</div>`;
	}

	rowHtml(r) {
		const wait = r.checked ? "" : `<small>${__("Checking website…")}</small>`;
		const extra = [
			r.lead && `<span class="tag ok">${__("In ERPNext")}</span> <a href="/app/lead/${encodeURIComponent(r.lead)}">${esc(r.lead)}</a>`,
			r.other_script_name && esc(r.other_script_name),
			r.also_known_as.length && __("Also listed as: {0}", [r.also_known_as.map(esc).join("; ")]),
			r.products.length && __("Products: {0}", [r.products.map(esc).join(", ")]),
			r.locations.length && __("+{0} more location(s)", [r.locations.length]) + ": " + r.locations.map((l) =>
				`<a href="${href(l.map)}" target="_blank" rel="noopener noreferrer">${esc(l.label || (l.address || "").split(",").slice(0, 2).join(",") || __("map"))}</a>`).join("; "),
			r.related.length && __("Related: {0}", [r.related.map(esc).join("; ")]),
			this.facts(r),
			r.mca_cin && __("Register: {0}, {1}{2}", [esc(r.mca_status || "?"), esc(r.mca_cin), r.mca_paid_capital ? ", " + __("paid-up {0}", [esc(r.mca_paid_capital)]) : ""]),
			r.registered_only && `<span class="tag">${__("Only in government register: no phone or map location yet")}</span>`,
			(r.sources || r.listing_updated) && __("Listed by {0}", [esc(r.sources || "?")]) + (r.listing_updated ? " · " + __("listing updated {0}", [esc(r.listing_updated.slice(0, 7))]) : ""),
		].filter(Boolean).map((x) => `<small>${x}</small>`).join("");
		return `<tr>
<td><input type="checkbox" data-c="${esc(r.company)}" ${this.ticked.has(r.company) ? "checked" : ""}></td>
<td><a href="/app/leadai-company/${encodeURIComponent(r.company)}"><strong>${esc(r.name)}</strong></a><small>${esc(r.category)}</small>${extra}</td>
<td>${this.trustHtml(r)}</td>
<td>${r.contact ? `${esc(r.contact)}<small>${esc(r.contact_role)} · <a href="${href(r.contact_source)}" target="_blank" rel="noopener noreferrer">${__("source")}</a></small>` : wait || "–"}</td>
<td>${r.phones.map((p) => this.phoneHtml(p, r.phone_info[p] || {})).join("") || "–"}</td>
<td>${r.emails.map((e) => `<a href="mailto:${esc(e)}">${esc(e)}</a>`).join("<br>") || wait || "–"}</td>
<td>${r.website ? `<a href="${href(r.website)}" target="_blank" rel="noopener noreferrer">${esc(r.website.replace(/^https?:\/\/(www\.)?/i, "").split("/")[0])}</a>` : "–"}${NOTE[r.site_status] ? `<small class="text-warning">${NOTE[r.site_status]}</small>` : ""}</td>
<td title="${esc(r.address)}">${esc(this.place(r.address))} <a href="${href(r.map)}" target="_blank" rel="noopener noreferrer">${__("Map")}</a></td></tr>`;
	}

	place(address) {
		// "Shop 4, Ring Road, Naroda, Ahmedabad, Gujarat 382330, India" -> "Naroda, Ahmedabad"
		const parts = (address || "").split(",").map((x) => x.trim()).filter((x) => x && !/^india$/i.test(x) && !/\d{6}/.test(x));
		return parts.slice(-2).join(", ");
	}

	facts(r) {
		const src = (s) => (/^https?:/i.test(s || "") ? ` <a href="${href(s)}" target="_blank" rel="noopener noreferrer">${__("source")}</a>` : s ? ` (${esc(s)})` : "");
		const parts = [
			r.established && __("Est. {0}", [esc(r.established)]) + src(r.established_source),
			r.employees && __("{0} employees", [esc(r.employees)]) + src(r.employees_source),
			r.turnover && __("Turnover {0}", [esc(r.turnover)]) + src(r.turnover_source),
			r.size_estimate && r.size_estimate !== "Shared building" && __("{0} building (~{1} m², estimate)", [__(r.size_estimate), (r.building_m2 || 0).toLocaleString()]),
		].filter(Boolean);
		return parts.length ? parts.join(" · ") : "";
	}

	trustHtml(r) {
		const t = r.trust || "Found";
		const why = [...(r.trust_reasons || []), ...(r.warnings || []).map((w) => "⚠ " + w)].join("\n");
		return `<span class="tag ${TRUST_CLASS[t] || ""}" title="${esc(why)}">${__(t)}</span>`
			+ (r.warnings || []).map((w) => `<small class="text-warning">${esc(w)}</small>`).join("")
			+ (r.last_checked ? `<small>${__("Checked {0}", [esc(r.last_checked.slice(0, 10))])}</small>` : "");
	}

	async recheck() {
		const companies = [...this.ticked];
		if (!companies.length) { frappe.msgprint(__("Tick the companies to check again first.")); return; }
		const n = await this.call("recheck", { companies });
		frappe.show_alert({ message: __("Checking {0} companies again. Rows update when done.", [n]), indicator: "blue" });
		const before = Object.fromEntries(this.rows.filter((r) => r && this.ticked.has(r.company)).map((r) => [r.company, r.last_checked]));
		const me = this.run;
		for (let i = 0; i < 120 && me === this.run; i++) {
			await new Promise((res) => setTimeout(res, 4000));
			const fresh = await this.call("get_companies", { companies });
			let changed = 0;
			for (const f of fresh) {
				const r = this.rows.find((x) => x && x.company === f.company);
				if (r && f.last_checked !== before[f.company]) { Object.assign(r, f, { checked: true }); changed++; }
			}
			if (changed) { this.draw(); this.pins(); }
			if (changed >= fresh.length) break;
		}
	}

	draw() {
		const f = this.filtered(), all = this.rows.filter(Boolean).length;
		this.$.find(".la-total").text(format_number(f.length, null, 0));
		this.$.find(".la-count").text(f.length !== all ? __("of {0}", [all]) : "");
		this.drawFilters();
		this.$.find("tbody").html(f.slice(0, this.shown).map((r) => this.rowHtml(r)).join("")
			|| `<tr><td colspan="8" class="la-empty">${all ? __("No companies match these filters.") : this.running ? __("Searching…") : __("Results will show here.")}</td></tr>`);
		this.$.find(".la-more").prop("hidden", f.length <= this.shown);
		this.updateLeadBtn();
	}

	updateLeadBtn() {
		this.leadBtn.text(this.ticked.size ? __("Create Leads ({0})", [this.ticked.size]) : __("Create Leads"));
	}

	async leaflet() {
		if (window.L) return true;
		if (this._leaflet) return this._leaflet;
		this._leaflet = new Promise((res) => {
			$("<link>", { rel: "stylesheet", href: "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" }).appendTo("head");
			const s = document.createElement("script");
			s.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
			s.onload = () => res(true);
			s.onerror = () => res(false);
			document.head.appendChild(s);
		});
		return this._leaflet;
	}

	async pins(fit) {
		const $map = this.$.find(".la-map");
		if ($map.prop("hidden")) return;
		if (!(await this.leaflet())) { $map.prop("hidden", true); this.$.find(".la-mapbtn").prop("hidden", true); return; }
		if (!this.map) {
			this.map = L.map($map[0], { preferCanvas: true });
			L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap contributors" }).addTo(this.map);
			this.layer = L.featureGroup().addTo(this.map);
		}
		this.map.invalidateSize();
		this.layer.clearLayers();
		for (const r of this.filtered()) {
			if (r.lat == null) continue;
			L.circleMarker([r.lat, r.lon], { radius: 5, weight: 1, fillOpacity: 0.6, color: r.lead ? "#2f855a" : "#2563eb" })
				.bindPopup(`<strong>${esc(r.name)}</strong><br>${r.phones.map(esc).join("<br>")}`).addTo(this.layer);
		}
		if (fit && this.layer.getLayers().length) this.map.fitBounds(this.layer.getBounds().pad(0.05), { maxZoom: 15 });
	}

	async createLeads() {
		const companies = [...this.ticked];
		if (!companies.length) { frappe.msgprint(__("Tick the companies to add as Leads first.")); return; }
		const industry = this.f("custom").val() ? null : this.f("industry").val();
		frappe.confirm(__("Create or update {0} Leads? Existing Leads are matched by company ID, website, phone and email, so no duplicates are made.", [companies.length]), async () => {
			const r = await frappe.call({ method: API + "create_leads", args: { companies, industry }, freeze: true,
				freeze_message: __("Creating Leads…") }).then((x) => x.message);
			if (r.queued) {
				frappe.msgprint(__("{0} companies are being added in the background. You will get a message when it is done.", [r.count]));
			} else {
				frappe.msgprint({
					title: __("Leads"),
					indicator: r.failed ? "orange" : "green",
					message: __("{0} created, {1} updated, {2} unchanged, {3} failed.", [r.created, r.updated, r.unchanged, r.failed])
						+ (r.errors.length ? "<br><br>" + r.errors.map(esc).join("<br>") : ""),
				});
				for (const row of this.rows) if (row && r.leads[row.company]) row.lead = r.leads[row.company];
			}
			this.ticked.clear();
			this.f("all").prop("checked", false);
			this.draw();
			this.pins();
		});
	}

	csv() {
		const f = this.filtered();
		if (!f.length) return;
		const data = [["Company", "Trust", "Why", "Warnings", "Contact person", "Role", "Phones", "Phone types", "Emails", "Website", "Address",
			"Latitude", "Longitude", "Established", "Employees", "Turnover", "Size estimate", "Building m2", "CIN", "Register status",
			"Paid-up capital", "Listed by", "Listing updated", "Last checked", "Products", "Also listed as", "Related", "Category", "Lead"]];
		for (const r of f) {
			data.push([r.name, r.trust, (r.trust_reasons || []).join("; "), (r.warnings || []).join("; "), r.contact, r.contact_role,
				r.phones.join(", "), r.phones.map((p) => (r.phone_info[p] || {}).type || "").join(", "),
				r.emails.join(", "), r.website, r.address, r.lat, r.lon, r.established, r.employees, r.turnover, r.size_estimate,
				r.building_m2, r.mca_cin, r.mca_status, r.mca_paid_capital, r.sources, r.listing_updated, r.last_checked,
				r.products.join("; "), r.also_known_as.join("; "), r.related.join("; "), r.category, r.lead]
				.map((v) => (/^[=+\-@]/.test(String(v ?? "")) ? "'" + v : v ?? "")));
		}
		frappe.tools.downloadify(data, null, "leadai-" + (this.f("city").val() || "search"));
	}
}
