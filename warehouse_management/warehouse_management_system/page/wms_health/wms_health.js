/* Warehouse Health Check: what is wrong in the warehouse today, worst first, each with a way to the spot on the map.
   Read-only. Switched on per warehouse in WMS Settings > Features. */
frappe.pages["wms-health"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Warehouse Health Check"),
		single_column: true,
	});
	wrapper.wms_health = new WmsHealth(page);
};

// opened from the map: /app/wms-health?warehouse=...
frappe.pages["wms-health"].on_page_show = function (wrapper) {
	const asked = frappe.route_options && frappe.route_options.warehouse;
	if (!asked || !wrapper.wms_health) return;
	frappe.route_options = null;
	wrapper.wms_health.open(asked);
};

class WmsHealth {
	constructor(page) {
		this.page = page;
		const reload = () => this.load();
		this.company = page.add_field({
			fieldname: "company",
			fieldtype: "Link",
			options: "Company",
			label: __("Company"),
			default: frappe.defaults.get_user_default("Company"),
			change: () => {
				if (this.company.get_value() === this.shown_company) return;
				this.shown_company = this.company.get_value();
				this.warehouse.set_value("");
				reload();
			},
		});
		this.warehouse = page.add_field({
			fieldname: "warehouse",
			fieldtype: "Link",
			options: "Warehouse",
			label: __("Warehouse"),
			get_query: () => ({ filters: { company: this.company.get_value() } }),
			change: reload,
		});
		page.set_primary_action(__("Refresh"), reload, "refresh");
		page.add_inner_button(__("Open Map"), () => frappe.set_route("warehouse-3d"));
		this.$body = $('<div class="wms-health">').appendTo(page.body);
		$(`<style>
			.wms-health{padding:var(--padding-md);display:grid;gap:var(--margin-md)}
			.wms-health .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:var(--margin-md)}
			.wms-health .box{border:1px solid var(--border-color);border-radius:var(--border-radius-md);background:var(--card-bg);padding:var(--padding-md)}
			.wms-health a.box{display:block;color:inherit;text-decoration:none}
			.wms-health .n{font-size:28px;font-weight:700;line-height:1.2;font-variant-numeric:tabular-nums}
			.wms-health .n.ok{color:var(--green-600)}
			.wms-health .hint{color:var(--text-muted);margin-bottom:var(--margin-sm)}
			.wms-health .scroll{overflow-x:auto}
			.wms-health table{margin:0}
			.wms-health td a{text-decoration:underline;text-underline-offset:3px}
			.wms-health td.num,.wms-health th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
			.wms-health .bad{color:var(--red-600)}
		</style>`).appendTo(page.body);
		this.shown_company = this.company.get_value();
		reload();
	}

	async open(warehouse) {
		const { message } = await frappe.db.get_value("Warehouse", warehouse, "company");
		this.shown_company = message.company;
		await this.company.set_value(message.company);
		await this.warehouse.set_value(warehouse); // loads
	}

	load() {
		const company = this.company.get_value();
		if (!company) return this.message(__("Pick a company."));
		const seq = (this.seq = (this.seq || 0) + 1);
		this.message(__("Checking…"));
		frappe
			.call({
				method: "warehouse_management.api.insights.get_health",
				type: "GET",
				args: { company, warehouse: this.warehouse.get_value() || undefined },
				silent: true,
			})
			.then((r) => seq === this.seq && this.show(r.message))
			.catch(() => {
				if (seq !== this.seq) return;
				this.message(
					__(
						"The Health Check could not run here. It may be switched off for this warehouse: see WMS Settings, Features."
					)
				);
			});
	}

	message(text) {
		this.$body.html(`<div class="box text-muted">${frappe.utils.escape_html(text)}</div>`);
	}

	show(data) {
		const esc = frappe.utils.escape_html;
		const money = (v) => format_currency(v, data.currency, 0);
		const skipped = (c) => c.needs_levels && !data.has_levels;
		const tiles = data.checks.map(
			(c) => `<a class="box" href="#" data-jump="${c.key}">
				<div class="n ${c.count || skipped(c) ? "" : "ok"}">${skipped(c) ? "–" : c.count}</div>
				<div>${esc(c.title)}</div>
				${c.value ? `<b>${money(c.value)}</b>` : ""}</a>`
		);
		const sections = data.checks.map((c) => {
			let body;
			if (skipped(c)) {
				body = `<div class="text-muted">${__(
					"Set up storage levels on the map to use this check."
				)}</div>`;
			} else if (!c.count) {
				body = `<div class="text-muted">${__("Nothing to do here.")}</div>`;
			} else {
				const has_item = c.rows.some((r) => r.item_code);
				const has_value = c.rows.some((r) => r.value !== undefined);
				body = `<div class="scroll"><table class="table table-sm"><thead><tr>
					${has_item ? `<th>${__("Item")}</th>` : ""}<th>${__("Location")}</th><th>${__("Problem")}</th>
					${has_value ? `<th class="num">${__("Value")}</th>` : ""}</tr></thead><tbody>
					${c.rows
						.map(
							(r, i) => `<tr>
						${
							has_item
								? `<td>${esc(
										r.item_name || r.item_code
								  )}<div class="text-muted small">${esc(r.item_code)}</div></td>`
								: ""
						}
						<td>${
							r.floor && r.slot
								? `<a href="#" data-check="${c.key}" data-row="${i}" title="${__(
										"Show on the map"
								  )}">${esc(r.warehouse)}</a>`
								: esc(r.warehouse)
						}</td>
						<td class="${r.bad ? "bad" : ""}">${esc(r.detail)}</td>
						${has_value ? `<td class="num">${r.value === undefined ? "" : money(r.value)}</td>` : ""}</tr>`
						)
						.join("")}
					</tbody></table></div>
					${
						c.count > c.rows.length
							? `<div class="text-muted small">${__("The {0} worst of {1}.", [
									c.rows.length,
									c.count,
							  ])}</div>`
							: ""
					}`;
			}
			return `<div class="box" data-section="${c.key}"><h5>${esc(
				c.title
			)}</h5><div class="hint">${esc(c.hint)}</div>${body}</div>`;
		});
		this.$body.html(`<div class="tiles">${tiles.join("")}</div>${sections.join("")}`);
		this.$body.find("[data-jump]").on("click", (e) => {
			e.preventDefault();
			this.$body
				.find(`[data-section="${e.currentTarget.dataset.jump}"]`)[0]
				.scrollIntoView({ behavior: "smooth" });
		});
		this.$body.find("[data-row]").on("click", (e) => {
			e.preventDefault();
			const { check, row } = e.currentTarget.dataset;
			const { floor, slot, warehouse } = data.checks.find((c) => c.key === check).rows[row];
			frappe.route_options = { floor, slot, level: warehouse };
			frappe.set_route("warehouse-3d");
		});
	}
}
