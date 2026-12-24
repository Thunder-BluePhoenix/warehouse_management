// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Channel Order", {
	refresh(frm) {
		if (!["Received", "Failed"].includes(frm.doc.status)) return;
		frm.add_custom_button(__("Try Again"), async () => {
			await frappe.call({
				method: "warehouse_management.api.channels.retry",
				args: { order_key: frm.doc.name },
			});
			frappe.show_alert(__("Being tried again. Reload in a moment."));
		});
	},
});
