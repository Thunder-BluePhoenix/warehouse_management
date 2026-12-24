// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

const DEMO_API = "warehouse_management.api.demo.";

frappe.ui.form.on("WMS Settings", {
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
			"Create the company WMS Demo with a small rack hall, sample items and stock? Your own companies are not changed."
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
					let text = __("Open the Warehouse Map and pick Demo Building.");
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
