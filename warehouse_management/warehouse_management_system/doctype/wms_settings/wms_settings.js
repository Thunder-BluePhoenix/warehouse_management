// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

const DEMO_API = "warehouse_management.api.demo.";

// What suits each kind of place. Choosing one ticks these and names the places; everything can be changed after.
const SHOP = [
	"enable_shop_look",
	"enable_stacked_floors",
	"stacked_first",
	"enable_shelf_stock",
	"enable_shelf_gaps",
	"enable_live_sales",
	"enable_replenishment",
	"enable_color_by",
	"enable_sales_view",
];
const STORE_TYPES = {
	Supermarket: {
		on: [...SHOP, "enable_expiry_view"],
		names: { zone: "Department", slot: "Aisle", level: "Shelf" },
	},
	"Clothing Store": {
		on: [...SHOP, "enable_size_grid"],
		names: { zone: "Department", slot: "Stand", level: "Shelf" },
	},
	"Other Shop": { on: SHOP, names: { zone: "Department", slot: "Stand", level: "Shelf" } },
	Mall: { on: SHOP, names: { building: "Mall", zone: "Shop", slot: "Stand", level: "Shelf" } },
};

frappe.ui.form.on("WMS Settings", {
	store_type(frm) {
		const type = STORE_TYPES[frm.doc.store_type];
		if (!type) return;
		const values = Object.fromEntries(type.on.filter((f) => !frm.doc[f]).map((f) => [f, 1]));
		for (const [role, name] of Object.entries(type.names))
			if (!frm.doc["label_" + role]) values["label_" + role] = __(name);
		if (!Object.keys(values).length) return;
		frm.set_value(values);
		frappe.show_alert(
			{
				message: __("{0} features are ticked. Look through them, then save.", [
					__(frm.doc.store_type),
				]),
				indicator: "blue",
			},
			7
		);
	},
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.enable_health_check) {
			frm.add_custom_button(__("Health Check"), () => frappe.set_route("wms-health"));
		}
		if (frm.doc.enable_replenishment) {
			frm.add_custom_button(__("Refill Rules"), () =>
				frappe.set_route("List", "Refill Rule")
			);
		}
		if (
			!frm.doc.is_default ||
			!frm.doc.enable_demo_warehouse ||
			!frappe.user.has_role("System Manager")
		)
			return;
		frappe.xcall(DEMO_API + "demo_exists").then((exists) => {
			if (exists) {
				frm.add_custom_button(
					__("Sell Something in the Demo Store"),
					() =>
						frappe.xcall(DEMO_API + "demo_sale").then((sold) =>
							frappe.show_alert({
								message: __("Sold: {0}", [frappe.utils.escape_html(sold)]),
								indicator: "green",
							})
						),
					__("Demo")
				);
				frm.add_custom_button(
					__("Remove Demo Warehouse"),
					() => remove_demo(frm),
					__("Demo")
				);
			} else {
				frm.add_custom_button(
					__("Create Demo Warehouse"),
					() => create_demo(frm),
					__("Demo")
				);
			}
		});
	},
});

function create_demo(frm) {
	frappe.confirm(
		__(
			"Create the company WMS Demo with a small rack hall, a store of three floors, sample items and stock? Your own companies are not changed."
		),
		() =>
			frappe
				.call({
					method: DEMO_API + "create_demo",
					freeze: true,
					freeze_message: __("Building the demo warehouse…"),
				})
				.then((r) => {
					frm.refresh();
					let text = __("Open the Warehouse Map and pick Demo Building, or Demo Store.");
					if (!r.message.batches) {
						text +=
							" " +
							__(
								"Batch tracking is off in Stock Settings, so the Expiry view has nothing to show."
							);
					}
					frappe.msgprint({
						title: __("Demo warehouse ready"),
						message: text,
						indicator: "green",
					});
				})
	);
}

function remove_demo(frm) {
	frappe.confirm(
		__(
			"Delete the company WMS Demo with all its warehouses, stock and sample items? This cannot be undone."
		),
		() =>
			frappe
				.call({
					method: DEMO_API + "remove_demo",
					freeze: true,
					freeze_message: __("Removing the demo warehouse…"),
				})
				.then(() => {
					frm.refresh();
					frappe.show_alert({
						message: __("Demo warehouse removed"),
						indicator: "green",
					});
				})
	);
}
