frappe.pages["leadai-finder"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("LeadAI Finder"), single_column: true });
	wrapper.finder = new LeadAIFinder(page);
};
frappe.pages["leadai-finder"].on_page_show = function (wrapper) {
	if (wrapper.finder) wrapper.finder.openSaved();
};

(() => {
const API = "leadai_erp.leadai.finder.";
const esc = (s) =>
	String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const href = (u) => (/^https?:\/\//i.test(u || "") ? esc(u) : "#");
const PAGE = 100;
const CAPITAL = [[100000, "₹1 lakh+"], [1000000, "₹10 lakh+"], [5000000, "₹50 lakh+"], [10000000, "₹1 Cr+"], [100000000, "₹10 Cr+"]];
const REG = { act: __("Registered & active"), reg: __("Registered (any status)"), none: __("Not in register"), closed: __("Closed / struck off") };

window.LeadAIFinder = class LeadAIFinder {
	constructor(page) {
		this.page = page;
		this.rows = [];
		this.ticked = new Set();
		this.inds = new Set();
		this.cats = new Set();
		this.shown = PAGE;
		this.req = 0;
		$(page.wrapper).closest(".page-container").addClass("leadai-page");
		const sec = (key, title, body, open = true) => `<section class="la-sec ${open ? "open" : ""}" data-sec="${key}">
			<button type="button" class="la-sec-h">${title}<span class="la-caret"></span></button>
			<div class="la-sec-b">${body}</div></section>`;
		const tog = (k, label) => `<label class="la-tog"><input type="checkbox" data-f="${k}"><span>${label}</span></label>`;
		this.$ = $(`<div class="leadai">
			<aside class="la-side">
				<div class="la-fhead">
					<span class="la-fcount"></span>
					<button type="button" class="btn btn-link btn-xs la-clear">${__("Clear")}</button>
				</div>
				<div class="la-scroll">
					<div class="la-group">${__("Companies")}</div>
					${sec("place", __("Location"), `
						<label>${__("State")}</label><select class="form-control input-xs" data-f="state"></select>
						<label>${__("City")}</label><select class="form-control input-xs" data-f="city"></select>
						<label>${__("Area")}</label><select class="form-control input-xs" data-f="area"></select>`)}
					${sec("ind", __("Industry"), `<input type="search" class="form-control input-xs" data-f="indq" placeholder="${__("Search industries")}">
						<div class="la-cats la-inds"></div>`)}
					${sec("kw", __("Business type keyword"), `<input class="form-control input-xs" data-f="keyword" maxlength="100" placeholder="${__("e.g. bearing, pump")}">`, false)}
					<div class="la-group">${__("Refine")}</div>
					${sec("q", __("Name / phone / email"), `<input type="search" class="form-control input-xs" data-f="q" placeholder="${__("Type to filter")}">`)}
					${sec("has", __("Contact details"), tog("fp", __("Has phone")) + tog("fm", __("Has mobile")) + tog("fe", __("Has email"))
						+ tog("fw", __("Has website")) + tog("fn", __("Not in ERPNext yet")))}
					${sec("reg", __("Government register"), `<div class="la-regnote"></div>
						<label>${__("Registration")}</label><select class="form-control input-xs" data-f="rg">
							<option value="">${__("Any")}</option>
							<option value="act">${__("Registered & active")}</option>
							<option value="reg">${__("Registered (any status)")}</option>
							<option value="none">${__("Not in register")}</option>
							<option value="closed">${__("Closed / struck off")}</option></select>
						<label>${__("Company age")}</label><select class="form-control input-xs" data-f="ra">
							<option value="">${__("Any")}</option>
							${[1, 3, 5, 10, 20].map((y) => `<option value="${y}">${__("{0}+ years", [y])}</option>`).join("")}</select>
						<label>${__("Paid-up capital")}</label><select class="form-control input-xs" data-f="rc">
							<option value="">${__("Any")}</option>
							${CAPITAL.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>`)}
					${sec("cat", __("Category"), `<input type="search" class="form-control input-xs" data-f="catq" placeholder="${__("Search categories")}">
						<div class="la-cats la-catlist"></div>`)}
				</div>
			</aside>
			<main class="la-main">
				<div class="la-head">
					<div class="la-title"><span class="la-total">0</span> ${__("companies")} <span class="la-count text-muted"></span></div>
					<div class="la-actions">
						<button type="button" class="btn btn-default btn-xs la-csv" title="${__("Download CSV")}">${frappe.utils.icon("download", "sm")}</button>
						<button type="button" class="btn btn-primary btn-xs la-leads">${__("Add to Leads")}</button>
					</div>
				</div>
				<div class="la-loadbar"></div>
				<div class="la-status" role="status"></div>
				<div class="la-pills"></div>
				<div class="la-saved" hidden><span class="la-savedon"></span>
					<button type="button" class="btn btn-default btn-xs la-loadmore" title="${__("Search this whole filter again on the newest data")}">${__("Load more")}</button></div>
				<div class="la-wrap"><table>
					<thead><tr><th><input type="checkbox" data-f="all" title="${__("Tick all shown")}"></th><th>${__("Company")}</th><th>${__("Category")}</th><th>${__("Phone")}</th><th>${__("Email")}</th><th>${__("Website")}</th><th>${__("Location")}</th></tr></thead>
					<tbody></tbody>
				</table>
				<button class="btn btn-default btn-sm la-more" hidden>${__("Show more")}</button></div>
			</main>
		</div>`).appendTo(page.main);

		this.leadBtn = this.$.find(".la-leads").on("click", () => this.addLeads());
		this.$.find(".la-csv").on("click", () => this.csv());
		this.$.find(".la-loadmore").on("click", () => this.loadMore());
		this.$.find(".la-clear").on("click", () => this.clearFilters());
		this.$.on("click", ".la-sec-h", (e) => $(e.currentTarget).parent().toggleClass("open"));
		page.add_menu_item(__("LeadAI Search Result"), () => frappe.set_route("List", "LeadAI Saved Search"));
		page.add_menu_item(__("All saved companies"), () => frappe.set_route("List", "LeadAI Company"));

		// Location, industry and keyword ask the server (fast, no queue); everything else filters in the browser.
		this.f("state").on("change", () => this.loadCities());
		this.f("city").on("change", () => this.loadAreas());
		this.f("area").on("change", () => this.load());
		this.f("keyword").on("input", () => this.load(900));  // every finished search is saved, so wait until typing stops
		this.$.find(".la-inds").on("click", "[data-ind]", (e) => {
			const i = e.currentTarget.dataset.ind;
			this.inds.has(i) ? this.inds.delete(i) : this.inds.add(i);
			this.drawInds();
			this.load(1000);  // every finished search is saved, so wait until the ticking stops
		});
		this.f("indq").on("input", () => this.drawInds());
		for (const k of ["q", "fe", "fp", "fm", "fw", "fn", "rg", "ra", "rc"]) this.f(k).on("input change", () => this.refilter());
		this.f("catq").on("input", () => this.drawCats());
		this.$.find(".la-catlist").on("click", "[data-cat]", (e) => {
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
			e.target.checked ? this.ticked.add(e.target.dataset.c) : this.ticked.delete(e.target.dataset.c);
			this.updateLeadBtn();
		});
		this.$.find(".la-more").on("click", () => { this.shown += PAGE * 2; this.draw(); });
		this.init();
	}

	f(name) { return this.$.find(`[data-f="${name}"]`); }
	say(text, err) { this.$.find(".la-status").text(text || "").toggleClass("err", !!err); }
	busy(on) { this.$.find(".la-loadbar").toggleClass("on", on); this.$.find(".la-wrap").toggleClass("la-dim", on); }
	fill($el, list, first) {
		$el.html((first !== undefined ? `<option value="">${esc(first)}</option>` : "") + list.map((x) => `<option>${esc(x)}</option>`).join(""));
	}
	fillAreas(list, first) {
		// get_areas returns {label, estate}; older servers returned plain names
		list = list.map((a) => (typeof a === "string" ? { label: a, estate: false } : a));
		const estates = list.filter((a) => a.estate), places = list.filter((a) => !a.estate);
		const opts = (l) => l.map((a) => `<option>${esc(a.label)}</option>`).join("");
		this.f("area").html(`<option value="">${esc(first)}</option>`
			+ (estates.length ? `<optgroup label="${__("Industrial estates")}">${opts(estates)}</optgroup>` : "")
			+ (places.length ? `<optgroup label="${__("Localities")}">${opts(places)}</optgroup>` : ""));
	}
	call(method, args) {
		return frappe.call({ method: API + method, args, freeze: false }).then((r) => r.message);
	}
	args() {
		return { state: this.f("state").val(), city: this.f("city").val(), area: this.f("area").val() || null,
			industries: [...this.inds], keyword: this.f("keyword").val() };
	}

	// The page opens empty: nothing is searched until the user picks a filter.
	async init() {
		this.ready = frappe.call({ method: "leadai_erp.leadai.api.get_options" }).then((r) => {
			this.opt = r.message;
			this.fill(this.f("state"), Object.keys(this.opt.states), __("Select state"));
			this.reset();
		});
	}
	reset() {
		this.f("state").val("");
		this.f("keyword").val("");
		this.inds.clear();
		this.drawInds();
		this.setRegister({}, "");
		this.loadCities();
	}
	// Opened from a row of LeadAI Search Result: /leadai-finder/<name>
	async openSaved() {
		const name = frappe.get_route()[1];
		if (!name) return;
		await this.ready;
		const s = await this.call("saved_filter", { name });
		if (!s || !this.opt.states[s.state]) return;
		this.f("state").val(s.state);
		this.f("keyword").val(s.keyword);
		this.inds = new Set(s.industries);
		this.drawInds();
		this.loadCities(s.city, s.area);
	}
	loadCities(pick, area) {
		this.fill(this.f("city"), this.opt.states[this.f("state").val()] || [], __("Select city"));
		if (pick) this.f("city").val(pick);
		this.loadAreas(area);
	}
	async loadAreas(area) {
		const state = this.f("state").val(), city = this.f("city").val();
		this.fill(this.f("area"), [], __("Whole city"));
		if (area) this.f("area").append(new Option(area, area, true, true));  // the full list may still be loading
		this.load();
		if (!city) return;
		let list = [];
		try { list = await frappe.call({ method: "leadai_erp.leadai.api.get_areas", args: { state, city }, freeze: false }).then((r) => r.message || []); }
		catch (e) { list = []; }
		if (state === this.f("state").val() && city === this.f("city").val()) {
			const now = this.f("area").val();
			this.fillAreas(list, __("Whole city"));
			if (now) this.f("area").val(now);
		}
	}

	// Ask the server for companies matching location + industry. Debounced, and older answers are dropped.
	load(wait = 0) {
		clearTimeout(this._t);
		this._t = setTimeout(() => this.fetch(), wait);
	}
	async fetch(keep = false) {
		const me = ++this.req, a = this.args();
		this.setSaved(null);
		if (!a.city || (!a.industries.length && !(a.keyword || "").trim())) {
			this.rows = []; this.ticked.clear(); this.cats.clear(); this.draw(); this.busy(false);
			this.say(!a.city ? __("Choose a state and city on the left.") : __("Pick at least one industry on the left."));
			return;
		}
		this.busy(true);
		try {
			const st = await this.call("city_status", { state: a.state, city: a.city });
			if (me !== this.req) return;
			if (!st.ready) {
				this.rows = []; this.draw();
				if (st.error) { this.busy(false); this.say(__("Could not get company data for {0}: {1}", [a.city, st.error]), true); return; }
				this.say(__("Getting company data for {0}. This happens only the first time a city is used and takes about a minute…", [a.city]));
				this._t = setTimeout(() => me === this.req && this.fetch(), 3000);
				return;
			}
			const d = await this.call("find", a);
			if (me !== this.req) return;
			this.rows = d.rows;
			if (!keep) { this.ticked.clear(); this.cats.clear(); this.shown = PAGE; }
			else {  // a company can drop out when the filter is searched again
				const now = new Set(d.rows.map((r) => r.company));
				for (const c of this.ticked) if (!now.has(c)) this.ticked.delete(c);
			}
			this.setRegister(d.register, a.state);
			this.say(__("Found {0} companies in {1}s.", [d.rows.length, d.took]));
			this.setSaved(d);
			this.draw();
			this.busy(false);
			if (d.refreshing) this.watchMore(a);  // somebody already pressed Load more for this filter
		} catch (e) {
			if (me === this.req) { this.busy(false); this.say(__("Could not load companies."), true); }
		}
	}

	setSaved(d) {
		this.$.find(".la-saved").prop("hidden", !d);
		if (!d) return;
		const when = d.searched_on ? frappe.datetime.str_to_user(d.searched_on) : "";
		const added = d.rows.filter((r) => r.new).length;
		this.$.find(".la-savedon").text((d.saved ? __("Saved result from {0}.", [when]) : __("Searched now and saved."))
			+ (added ? " " + __("{0} new, shown first.", [added]) : ""));
		this.moreBusy(false);
	}
	moreBusy(on) {
		this.$.find(".la-loadmore").prop("disabled", on).text(on ? __("Searching again…") : __("Load more"));
	}

	// Search the whole filter again in the background. The saved result stays on screen until it is done.
	async loadMore() {
		const a = this.args();
		this.moreBusy(true);
		try { await this.call("load_more", a); }
		catch (e) { this.moreBusy(false); return; }
		this.watchMore(a);
	}
	async watchMore(a) {
		const same = () => JSON.stringify(this.args()) === JSON.stringify(a);
		if (!same()) return;
		const me = this.watch = (this.watch || 0) + 1;
		this.moreBusy(true);
		this.say(__("Searching again. If new map data is out, it is downloaded first, which takes about a minute…"));
		for (;;) {
			await new Promise((res) => setTimeout(res, 2000));
			if (me !== this.watch || !same()) return;  // the filter was changed meanwhile
			let st;
			try { st = await this.call("load_more_status", a); } catch (e) { continue; }
			if (me !== this.watch || !same()) return;
			if (st.running) continue;
			if (st.error) { this.moreBusy(false); this.say(__("Load more failed: {0}. The saved result is unchanged.", [st.error]), true); return; }
			await this.fetch(true);
			if (!same()) return;
			const added = this.rows.filter((r) => r.new).length;
			this.say((added ? __("{0} new companies found, {1} in total.", [added, this.rows.length])
				: __("No new companies. All {0} are already shown.", [this.rows.length])) + (st.note ? " " + st.note : ""));
			return;
		}
	}

	refilter() { this.shown = PAGE; this.draw(); }

	filtered() {
		const q = (this.f("q").val() || "").trim().toLowerCase();
		const on = (k) => this.f(k).prop("checked");
		const fe = on("fe"), fp = on("fp"), fm = on("fm"), fw = on("fw"), fn = on("fn"), cats = this.cats;
		const rg = this.f("rg").val(), ra = +this.f("ra").val() || 0, rc = +this.f("rc").val() || 0, year = new Date().getFullYear();
		const reg = (r) => {
			const m = r.mca;
			if (rg === "act" && !(m && m.active)) return false;
			if (rg === "reg" && !m) return false;
			if (rg === "none" && m) return false;
			if (rg === "closed" && !(m && !m.active)) return false;
			if (ra && !(m && m.year && year - m.year >= ra)) return false;
			if (rc && !(m && m.paid_value >= rc)) return false;
			return true;
		};
		const mobile = (r) => r.phones.some((p) => (r.phone_info[p] || {}).type === "Mobile");
		return this.rows.filter((r) => (!fe || r.emails.length) && (!fp || r.phones.length) && (!fm || mobile(r)) && (!fw || r.website)
			&& (!fn || !r.lead) && (!cats.size || cats.has(r.category)) && reg(r)
			&& (!q || [r.name, r.address, r.category, ...r.emails, ...r.phones, ...r.also_known_as, ...r.products].join(" ").toLowerCase().includes(q)));
	}

	activeFilters() {
		const out = [];
		for (const i of this.inds) out.push(["ind:" + i, i]);
		const kw = (this.f("keyword").val() || "").trim();
		if (kw) out.push(["kw", __("Keyword: {0}", [kw])]);
		if (this.f("area").val()) out.push(["area", this.f("area").val()]);
		const q = (this.f("q").val() || "").trim();
		if (q) out.push(["q", __("Contains: {0}", [q])]);
		const names = { fp: __("Has phone"), fm: __("Has mobile"), fe: __("Has email"), fw: __("Has website"), fn: __("Not in ERPNext yet") };
		for (const k in names) if (this.f(k).prop("checked")) out.push([k, names[k]]);
		if (this.f("rg").val()) out.push(["rg", REG[this.f("rg").val()]]);
		if (this.f("ra").val()) out.push(["ra", __("{0}+ years old", [this.f("ra").val()])]);
		if (this.f("rc").val()) out.push(["rc", __("Paid-up {0}", [this.f("rc").find("option:selected").text()])]);
		for (const c of this.cats) out.push(["cat:" + c, c]);
		return out;
	}
	dropPill(key) {
		if (key.startsWith("ind:")) { this.inds.delete(key.slice(4)); this.drawInds(); this.load(); return; }
		if (key === "kw") { this.f("keyword").val(""); this.load(); return; }
		if (key === "area") { this.f("area").val(""); this.load(); return; }
		if (key === "q") this.f("q").val("");
		else if (["rg", "ra", "rc"].includes(key)) this.f(key).val("");
		else if (key.startsWith("cat:")) this.cats.delete(key.slice(4));
		else this.f(key).prop("checked", false);
		this.refilter();
	}
	clearFilters() {
		this.f("q").val("");
		for (const k of ["fe", "fp", "fm", "fw", "fn"]) this.f(k).prop("checked", false);
		for (const k of ["rg", "ra", "rc"]) this.f(k).val("");
		this.cats.clear();
		this.reset();
	}

	chips($el, entries, selected, attr, empty) {
		$el.html(entries.map(([v, n]) =>
			`<button type="button" class="la-cat ${selected.has(v) ? "on" : ""}" data-${attr}="${esc(v)}"><span>${esc(v)}</span>${n == null ? "" : `<b>${n}</b>`}</button>`).join("")
			|| `<span class="text-muted">${empty}</span>`);
	}
	drawInds() {
		if (!this.opt) return;
		const q = (this.f("indq").val() || "").trim().toLowerCase();
		const list = this.opt.industries.filter((i) => !q || i.toLowerCase().includes(q) || this.inds.has(i))
			.sort((a, b) => this.inds.has(b) - this.inds.has(a));
		this.chips(this.$.find(".la-inds"), list.map((i) => [i, this.inds.has(i) ? "✓" : null]), this.inds, "ind", __("No industries match"));
	}
	drawCats() {
		const counts = {};
		for (const r of this.rows) if (r.category) counts[r.category] = (counts[r.category] || 0) + 1;
		const q = (this.f("catq").val() || "").trim().toLowerCase();
		const list = Object.entries(counts).filter(([c]) => !q || c.toLowerCase().includes(q) || this.cats.has(c))
			.sort((a, b) => this.cats.has(b[0]) - this.cats.has(a[0]) || b[1] - a[1]).slice(0, 40);
		this.chips(this.$.find(".la-catlist"), list, this.cats, "cat", this.rows.length ? __("No categories match") : __("No results yet"));
	}
	drawFilters() {
		const act = this.activeFilters();
		this.$.find(".la-fcount").text(act.length ? __("{0} filter(s)", [act.length]) : __("No filters"));
		this.$.find(".la-pills").html(act.map(([k, label]) =>
			`<span class="la-pill">${esc(label)}<button type="button" data-pill="${esc(k)}" title="${__("Remove")}">×</button></span>`).join(""));
		this.drawCats();
		this.drawRegCounts();
	}

	drawRegCounts() {
		const n = { act: 0, reg: 0, none: 0, closed: 0 };
		for (const r of this.rows) {
			if (!r.mca) { n.none++; continue; }
			n.reg++;
			r.mca.active ? n.act++ : n.closed++;
		}
		const ready = this.register && this.register.ready;
		this.f("rg").find("option").each((_i, o) => { if (o.value) o.textContent = REG[o.value] + (ready ? ` (${n[o.value]})` : ""); });
	}
	setRegister(reg, state) {
		this.register = reg || {};
		const ready = !!this.register.ready;
		this.$.find('[data-f="rg"], [data-f="ra"], [data-f="rc"]').prop("disabled", !ready);
		const matched = this.rows.filter((r) => r.mca).length;
		let note;
		if (!state) note = __("Choose a state and city first.");
		else if (ready) note = __("{0} register: {1} companies (government data of {2}). {3} of the {4} found here are registered.",
			[esc(state), format_number(this.register.rows || 0, null, 0), esc(this.register.updated || "?"), matched, this.rows.length]);
		else if (this.register.no_key) note = __("Add your free data.gov.in API key in {0} to use these filters.",
			[`<a href="/app/leadai-settings">${__("LeadAI Settings")}</a>`]);
		else if (this.register.downloading) note = __("Getting the {0} company register in the background. This happens once a month and takes a few minutes; these filters switch on by themselves.", [esc(state)]);
		else note = esc(this.register.note || __("The register is not available for {0} yet.", [state]));
		this.$.find(".la-regnote").html(note).toggleClass("err", !!state && !ready && !this.register.no_key && !this.register.downloading);
		clearTimeout(this._reg);
		if (!ready && this.register.downloading) this._reg = setTimeout(() => this.pollRegister(state), 20000);
	}
	async pollRegister(state) {
		if (state !== this.f("state").val()) return;
		try {
			const st = await this.call("register_state", { state });
			if (state !== this.f("state").val()) return;
			if (st.ready) this.fetch(true);  // reload the same results, now with register details
			else this.setRegister(st, state);
		} catch (e) { /* try again on the next search */ }
	}

	place(address) {
		const parts = (address || "").split(",").map((x) => x.trim()).filter((x) => x && !/^india$/i.test(x) && !/\d{6}/.test(x));
		return parts.slice(-2).join(", ");
	}
	rowHtml(r) {
		const sub = [
			r.new && `<span class="tag new">${__("New")}</span>`,
			r.lead && `<span class="tag ok">${__("In ERPNext")}</span> <a href="/app/lead/${encodeURIComponent(r.lead)}">${esc(r.lead)}</a>`,
			r.mca && `<span class="tag ${r.mca.active ? "ok" : "bad"}" title="${esc(r.mca.class || "")} · ${esc(r.mca.industry || "")}">${esc(r.mca.active ? __("Registered") : r.mca.status)}</span> `
				+ [esc(r.mca.cin), r.mca.year && __("since {0}", [r.mca.year]), r.mca.paid && __("{0} paid-up", [esc(r.mca.paid)])].filter(Boolean).join(" · "),
			r.also_known_as.length && __("Also listed as: {0}", [r.also_known_as.map(esc).join("; ")]),
			r.products.length && __("Products: {0}", [r.products.map(esc).join(", ")]),
			r.locations.length && __("+{0} more location(s)", [r.locations.length]),
		].filter(Boolean).map((x) => `<small>${x}</small>`).join("");
		const phones = r.phones.map((p) => {
			const t = (r.phone_info[p] || {}).type;
			return `<div class="ph"><a href="tel:${esc(p.replace(/\s/g, ""))}">${esc(p)}</a>${t && !["Other", "Unknown"].includes(t) ? ` <span class="tag">${esc(t)}</span>` : ""}</div>`;
		}).join("");
		return `<tr>
<td><input type="checkbox" data-c="${esc(r.company)}" ${this.ticked.has(r.company) ? "checked" : ""}></td>
<td><strong>${esc(r.name)}</strong>${sub}</td>
<td>${esc(r.category) || "–"}</td>
<td>${phones || "–"}</td>
<td>${r.emails.map((e) => `<a href="mailto:${esc(e)}">${esc(e)}</a>`).join("<br>") || "–"}</td>
<td>${r.website ? `<a href="${href(r.website)}" target="_blank" rel="noopener noreferrer">${esc(r.website.replace(/^https?:\/\/(www\.)?/i, "").split("/")[0])}</a>` : "–"}</td>
<td title="${esc(r.address)}">${esc(this.place(r.address))} <a href="${href(r.map)}" target="_blank" rel="noopener noreferrer">${__("Map")}</a></td></tr>`;
	}
	draw() {
		const f = this.filtered(), all = this.rows.length;
		this.$.find(".la-total").text(format_number(f.length, null, 0));
		this.$.find(".la-count").text(f.length !== all ? __("of {0}", [all]) : "");
		this.drawFilters();
		this.$.find("tbody").html(f.slice(0, this.shown).map((r) => this.rowHtml(r)).join("")
			|| `<tr><td colspan="7" class="la-empty">${all ? __("No companies match these filters.") : __("No companies yet. Change the filters on the left.")}</td></tr>`);
		this.$.find(".la-more").prop("hidden", f.length <= this.shown);
		this.f("all").prop("checked", false);
		this.updateLeadBtn();
	}
	updateLeadBtn() {
		this.leadBtn.text(this.ticked.size ? __("Add to Leads ({0})", [this.ticked.size]) : __("Add to Leads"));
	}

	addLeads() {
		const keys = [...this.ticked];
		if (!keys.length) { frappe.msgprint(__("Tick the companies to add as Leads first.")); return; }
		frappe.confirm(__("Create or update {0} Leads? Existing Leads are matched by website, phone and email, so no duplicates are made.", [keys.length]), async () => {
			const r = await frappe.call({ method: API + "add_leads", args: { ...this.args(), keys }, freeze: true,
				freeze_message: __("Creating Leads…") }).then((x) => x.message);
			if (r.queued) {
				frappe.msgprint(__("{0} companies are being added in the background. You will get a message when it is done.", [r.count]));
			} else {
				frappe.msgprint({ title: __("Leads"), indicator: r.failed ? "orange" : "green",
					message: __("{0} created, {1} updated, {2} unchanged, {3} failed.", [r.created, r.updated, r.unchanged, r.failed])
						+ (r.errors.length ? "<br><br>" + r.errors.map(esc).join("<br>") : "") });
				for (const row of this.rows) if (r.leads[row.company]) row.lead = r.leads[row.company];
			}
			this.ticked.clear();
			this.draw();
		});
	}

	csv() {
		const f = this.filtered();
		if (!f.length) return;
		const data = [["Company", "Category", "Phones", "Phone types", "Emails", "Website", "Address", "Latitude", "Longitude", "Products", "Also listed as", "Lead",
			"CIN", "Register status", "Registered on", "Paid-up capital", "Register industry"]];
		for (const r of f) {
			data.push([r.name, r.category, r.phones.join(", "), r.phones.map((p) => (r.phone_info[p] || {}).type || "").join(", "),
				r.emails.join(", "), r.website, r.address, r.lat, r.lon, r.products.join("; "), r.also_known_as.join("; "), r.lead,
				...(r.mca ? [r.mca.cin, r.mca.status, r.mca.registered, r.mca.paid_value, r.mca.industry] : ["", "", "", "", ""])]
				.map((v) => (/^[=+\-@]/.test(String(v ?? "")) ? "'" + v : v ?? "")));
		}
		frappe.tools.downloadify(data, null, "leadai-" + (this.f("city").val() || "companies"));
	}
};
})();
