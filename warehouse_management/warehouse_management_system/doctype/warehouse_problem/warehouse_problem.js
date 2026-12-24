// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Warehouse Problem", {
	setup(frm) {
		frm.set_query("reference_doctype", () => ({
			filters: { name: ["in", ["Purchase Receipt", "Gate Entry"]] },
		}));
		frm.set_query("location", () => ({ filters: { wt_warehouse_type: ["is", "set"] } }));
	},
	refresh(frm) {
		frappe
			.xcall("warehouse_management.api.problems.get_report_form", {
				location: frm.doc.location,
			})
			.then((r) => frm.fields_dict.problem_type.set_data(r.types));
		if (frm.is_new()) return;
		if (frm.doc.status === "Open") {
			frm.add_custom_button(__("Mark as Fixed"), () => {
				frm.set_value("status", "Fixed");
				frm.save();
			}).addClass("btn-primary");
		}
		if (frm.doc.location) {
			frm.add_custom_button(__("Show on the Map"), () =>
				frappe
					.xcall("warehouse_management.api.problems.get_place", {
						location: frm.doc.location,
					})
					.then((place) => {
						frappe.route_options = place;
						frappe.set_route("warehouse-3d");
					})
			);
		}
	},
});
