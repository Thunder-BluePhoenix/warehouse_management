// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

const DEMO_API = "warehouse_management.api.demo.";

frappe.ui.form.on("WMS Settings", {
	// what suits a kind of business is on its Place Type; everything can be changed after
	async store_type(frm) {
		if (!frm.doc.store_type) return;
		const type = await frappe.db.get_doc("Place Type", frm.doc.store_type);
		const wanted = Object.entries(type).filter(
			([field, value]) =>
				value && /^(enable|label|learn|stacked)_/.test(field) && frm.fields_dict[field]
		);
		const values = Object.fromEntries(
			wanted
				.filter(([field]) => !frm.doc[field])
				.map(([field, value]) => [field, value === 1 ? 1 : __(value)])
		);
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
		if (frm.doc.enable_loss_watch) {
			frm.add_custom_button(__("Shelf Checks"), () =>
				frappe.set_route("List", "Shelf Check")
			);
		}
		if (frm.doc.enable_shelf_devices) {
			frm.add_custom_button(__("Shelf Devices"), () =>
				frappe.set_route("List", "Shelf Device")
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
