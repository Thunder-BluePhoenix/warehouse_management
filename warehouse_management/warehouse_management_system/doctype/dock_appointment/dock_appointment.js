// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Dock Appointment", {
	refresh: (frm) => frm.trigger("warehouse"),
	async warehouse(frm) {
		if (!frm.doc.warehouse) return;
		const { message } = await frappe.call({
			method: "warehouse_management.api.docks.get_docks",
			args: { warehouse: frm.doc.warehouse },
		});
		frm.fields_dict.dock.set_data(message || []);
	},
});
