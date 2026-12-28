// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Courier Parcel", {
	async refresh(frm) {
		if (frm.is_new()) return;
		const { message } = await frappe.db.get_value("Courier", frm.doc.courier, "tracking_url");
		const url = message && message.tracking_url;
		if (url && /^https?:/.test(url))
			frm.add_custom_button(__("Track"), () =>
				window.open(
					url.replace("{0}", encodeURIComponent(frm.doc.tracking_no)),
					"_blank",
					"noopener"
				)
			);
		if (frm.doc.status === "Ready")
			frm.add_custom_button(__("Cancel This Label"), () =>
				frappe.confirm(
					__("Cancel this label? Its tracking number is not used again."),
					async () => {
						await frappe.call({
							method: "warehouse_management.api.couriers.cancel_parcel",
							args: { parcel: frm.doc.name },
						});
						frm.reload_doc();
					}
				)
			);
	},
});
