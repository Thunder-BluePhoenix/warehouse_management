// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

// Adds Actions > Create Wave to ERPNext's Sales Order list while some WMS Settings has wave picking on.
(() => {
	const settings = (frappe.listview_settings["Sales Order"] =
		frappe.listview_settings["Sales Order"] || {});
	const onload = settings.onload;
	settings.onload = function (listview) {
		if (onload) onload.call(this, listview);
		if (!frappe.model.can_create("Pick List") || !frappe.model.can_read("WMS Settings"))
			return;
		frappe.db.count("WMS Settings", { filters: { enable_wave_picking: 1 } }).then((n) => {
			if (n) listview.page.add_action_item(__("Create Wave"), () => create_wave(listview));
		});
	};

	async function create_wave(listview) {
		const orders = listview.get_checked_items(true);
		const { company } = (await frappe.db.get_value("Sales Order", orders[0], "company"))
			.message;
		const buildings = await frappe.db.get_list("Warehouse", {
			filters: { wt_warehouse_type: "Building", disabled: 0, company },
			limit: 2,
		});
		frappe.prompt(
			{
				fieldname: "warehouse",
				fieldtype: "Link",
				options: "Warehouse",
				label: __("Pick From"),
				reqd: 1,
				default: buildings.length === 1 ? buildings[0].name : undefined,
				description: __("A building, floor or zone. Only stock under it is picked."),
				get_query: () => ({ filters: { is_group: 1, disabled: 0, company } }),
			},
			async ({ warehouse }) => {
				const r = await frappe.call({
					method: "warehouse_management.api.wave.create_wave",
					args: { orders, warehouse },
					freeze: true,
					freeze_message: __("Planning the walk…"),
				});
				show_wave(r.message);
				listview.clear_checked_items();
			},
			__("Create a wave from {0} order(s)", [orders.length]),
			__("Create")
		);
	}

	function show_wave(wave) {
		const esc = frappe.utils.escape_html;
		const lines = [
			__("Pick List {0} holds {1} order(s).", [
				frappe.utils.get_form_link("Pick List", wave.pick_list, true),
				wave.orders.length,
			]),
		];
		if (wave.short.length)
			lines.push(__("Not enough stock for all of: {0}", [wave.short.map(esc).join(", ")]));
		wave.skipped.forEach((s) =>
			lines.push(__("Left out {0}: {1}", [esc(s.order), esc(s.reason)]))
		);
		const dialog = frappe.msgprint({
			title: __("Wave ready"),
			indicator: wave.short.length || wave.skipped.length ? "orange" : "green",
			message: lines.join("<br>"),
			primary_action: {
				label: __("Pick Now"),
				action: () => {
					dialog.hide();
					frappe.route_options = { task: "pick", pick_list: wave.pick_list };
					frappe.set_route("wms-scan");
				},
			},
		});
	}
})();
