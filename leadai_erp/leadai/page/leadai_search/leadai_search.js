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

class LeadAISearch {
	constructor(page) {
		this.page = page;
		this.rows = [];
		this.ticked = new Set();
		this.shown = 100;
		this.run = 0;
		this.search = null;
		this.$ = $(`<div class="leadai">
			<div class="la-form">
				<div><label>${__("State")}</label><select class="form-control" data-f="state"></select></div>
				<div><label>${__("City")}</label><select class="form-control" data-f="city"></select></div>
				<div><label>${__("Area")}</label><select class="form-control" data-f="area"></select></div>
				<div><label>${__("Industry")}</label><select class="form-control" data-f="industry"></select></div>
				<div><label>${__("Or type your own")}</label><input class="form-control" data-f="custom" maxlength="100" placeholder="${__("e.g. bearing, pump")}"></div>
			</div>
			<div class="la-status" role="status">${__("Choose a place and an industry, then press Find.")}</div>
			<div class="la-res" hidden>
				<div class="la-bar">
					<input type="search" class="form-control" data-f="q" placeholder="${__("Filter results")}">
					<label><input type="checkbox" data-f="fe">${__("Has email")}</label>
					<label><input type="checkbox" data-f="fp">${__("Has phone")}</label>
					<label><input type="checkbox" data-f="fc">${__("Has contact person")}</label>
					<label><input type="checkbox" data-f="fn">${__("Not in ERPNext yet")}</label>
					<span class="la-count text-muted"></span>
				</div>
				<div class="la-map"></div>
				<div class="la-wrap"><table>
					<thead><tr><th><input type="checkbox" data-f="all" title="${__("Tick all shown")}"></th><th>${__("Company")}</th><th>${__("Contact person")}</th><th>${__("Phone")}</th><th>${__("Email")}</th><th>${__("Website")}</th><th>${__("Address")}</th></tr></thead>
					<tbody></tbody>
				</table></div>
				<button class="btn btn-default btn-sm la-more">${__("Show more")}</button>
			</div>
		</div>`).appendTo(page.main);

		page.set_primary_action(__("Find"), () => this.find(), "search");
		this.leadBtn = page.set_secondary_action(__("Create Leads"), () => this.createLeads());
		page.add_menu_item(__("Download CSV"), () => this.csv());
		page.add_menu_item(__("Stop search"), () => this.stop());
		page.add_menu_item(__("Past searches"), () => frappe.set_route("List", "LeadAI Search"));
		page.add_menu_item(__("All companies"), () => frappe.set_route("List", "LeadAI Company"));
		page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "LeadAI Settings"));

		this.f("state").on("change", () => this.loadCities());
		this.f("city").on("change", () => this.loadAreas());
		for (const k of ["q", "fe", "fp", "fc", "fn"]) this.f(k).on("input change", () => { this.shown = 100; this.draw(); this.pins(); });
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

	f(name) { return this.$.find(`[data-f="${name}"]`); }
	say(text, err) { this.$.find(".la-status").text(text).toggleClass("err", !!err); }
	fill($el, list, first) {
		$el.html((first !== undefined ? `<option value="">${esc(first)}</option>` : "") + list.map((x) => `<option>${esc(x)}</option>`).join(""));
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
			this.fill(this.f("area"), list, label);
			if (pick) this.f("area").val(pick);
		}
	}

	async find() {
		const args = { state: this.f("state").val(), city: this.f("city").val(), area: this.f("area").val(),
			industry: this.f("industry").val(), custom_words: this.f("custom").val() };
		const name = await this.call("start_search", args);
		this.follow(name, false);
	}

	async follow(name, resuming) {
		const me = ++this.run;
		this.search = name;
		localStorage.setItem("leadai_last_search", name);
		this.rows = []; this.ticked.clear(); this.shown = 100;
		this.$.find(".la-res").prop("hidden", true);
		let since = -1;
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
				if (this.rows.length) {
					this.$.find(".la-res").prop("hidden", false);
					if (first) this.pins(true);
					if (d.rows.length) this.draw();
				}
				if (d.status === "Queued") this.say(__("Waiting for a free worker…"));
				else if (d.status === "Finding") this.say(__("Finding companies. The first search in a city takes about 30 seconds."));
				else if (d.status === "Checking websites") this.say(__("Found {0} companies. Checking websites for emails and contact names: {1} of {2}.", [d.total, d.done, d.total]));
				else {
					const n = (k) => this.rows.filter(k).length;
					this.say(this.rows.length
						? __("{0} companies: {1} with phone, {2} with email, {3} with website, {4} with contact person, {5} already in ERPNext.",
							[this.rows.length, n((r) => r.phones.length), n((r) => r.emails.length), n((r) => r.website), n((r) => r.contact), n((r) => r.lead)])
							+ (d.status === "Stopped" ? " " + __("(stopped)") : "")
						: __("No companies found. Try the whole city or a different industry word."));
					break;
				}
				await new Promise((res) => setTimeout(res, 1500));
			}
		} catch (e) {
			if (me === this.run) this.say(__("Could not load this search."), true);
		}
	}

	async stop() {
		if (this.search) { await this.call("stop_search", { search: this.search }); this.say(__("Stopping…")); }
	}

	filtered() {
		const q = (this.f("q").val() || "").trim().toLowerCase();
		const fe = this.f("fe").prop("checked"), fp = this.f("fp").prop("checked"), fc = this.f("fc").prop("checked"), fn = this.f("fn").prop("checked");
		return this.rows.filter((r) => r && (!fe || r.emails.length) && (!fp || r.phones.length) && (!fc || r.contact) && (!fn || !r.lead)
			&& (!q || [r.name, r.contact, r.address, r.category, ...r.emails, ...r.phones, ...r.also_known_as, ...r.products, ...r.related].join(" ").toLowerCase().includes(q)));
	}

	phoneHtml(p, i) {
		const tags = [
			i.type && !["Other", "Unknown"].includes(i.type) ? `<span class="tag">${esc(i.type)}</span>` : "",
			i.on_site ? `<span class="tag ok">${__("On website")}</span>` : "",
			i.listings > 1 ? `<span class="tag">${__("{0} listings", [i.listings])}</span>` : "",
			i.shared ? `<span class="tag warn">${__("Shared by many businesses")}</span>` : "",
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
		].filter(Boolean).map((x) => `<small>${x}</small>`).join("");
		return `<tr>
<td><input type="checkbox" data-c="${esc(r.company)}" ${this.ticked.has(r.company) ? "checked" : ""}></td>
<td><a href="/app/leadai-company/${encodeURIComponent(r.company)}"><strong>${esc(r.name)}</strong></a><small>${esc(r.category)}</small>${extra}</td>
<td>${r.contact ? `${esc(r.contact)}<small>${esc(r.contact_role)} · <a href="${href(r.contact_source)}" target="_blank" rel="noopener noreferrer">${__("source")}</a></small>` : wait || "–"}</td>
<td>${r.phones.map((p) => this.phoneHtml(p, r.phone_info[p] || {})).join("") || "–"}</td>
<td>${r.emails.map((e) => `<a href="mailto:${esc(e)}">${esc(e)}</a>`).join("<br>") || wait || "–"}</td>
<td>${r.website ? `<a href="${href(r.website)}" target="_blank" rel="noopener noreferrer">${esc(r.website.replace(/^https?:\/\/(www\.)?/i, "").split("/")[0])}</a>` : "–"}${NOTE[r.site_status] ? `<small class="text-warning">${NOTE[r.site_status]}</small>` : ""}</td>
<td>${esc(r.address)} <a href="${href(r.map)}" target="_blank" rel="noopener noreferrer">${__("Map")}</a></td></tr>`;
	}

	draw() {
		const f = this.filtered();
		this.$.find(".la-count").text(__("{0} of {1} companies", [f.length, this.rows.filter(Boolean).length]));
		this.$.find("tbody").html(f.slice(0, this.shown).map((r) => this.rowHtml(r)).join("")
			|| `<tr><td colspan="7">${__("No companies match these filters.")}</td></tr>`);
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
		if (!(await this.leaflet())) { $map.prop("hidden", true); return; }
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
		const data = [["Company", "Contact person", "Role", "Phones", "Phone types", "Emails", "Website", "Address", "Latitude", "Longitude",
			"Products", "Also listed as", "Related", "Category", "Lead"]];
		for (const r of f) {
			data.push([r.name, r.contact, r.contact_role, r.phones.join(", "), r.phones.map((p) => (r.phone_info[p] || {}).type || "").join(", "),
				r.emails.join(", "), r.website, r.address, r.lat, r.lon, r.products.join("; "), r.also_known_as.join("; "),
				r.related.join("; "), r.category, r.lead]
				.map((v) => (/^[=+\-@]/.test(String(v ?? "")) ? "'" + v : v ?? "")));
		}
		frappe.tools.downloadify(data, null, "leadai-" + (this.f("city").val() || "search"));
	}
}
