// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

const CLIENTS_API = "warehouse_management.api.clients.";

frappe.ui.form.on("Client Rate", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Make Invoice"), () => {
			const month = frappe.datetime.add_months(frappe.datetime.month_start(), -1);
			const dialog = new frappe.ui.Dialog({
				title: __("Bill a period"),
				fields: [
					{
						fieldname: "start",
						fieldtype: "Date",
						label: __("From"),
						default: month,
						reqd: 1,
					},
					{
						fieldname: "end",
						fieldtype: "Date",
						label: __("To"),
						default: frappe.datetime.add_days(frappe.datetime.month_start(), -1),
						reqd: 1,
					},
					{ fieldname: "found", fieldtype: "HTML" },
				],
				primary_action_label: __("Make Draft Invoice"),
				primary_action: async (values) => {
					const r = await frappe.call({
						method: CLIENTS_API + "make_invoice",
						args: { client_rate: frm.doc.name, ...values },
						freeze: true,
					});
					dialog.hide();
					frappe.set_route("Form", "Sales Invoice", r.message);
				},
				secondary_action_label: __("Count First"),
				secondary_action: async () => {
					const { start, end } = dialog.get_values() || {};
					if (!start) return;
					const { message: m } = await frappe.call({
						method: CLIENTS_API + "get_charges",
						args: { client_rate: frm.doc.name, start, end },
					});
					dialog.fields_dict.found.$wrapper.html(
						`<p>${__("Storage: {0} ({1})", [m.storage, __(frm.doc.storage_basis)])}<br>
						${__("Handled in: {0}, out: {1}", [m.handled_in, m.handled_out])}</p>`
					);
				},
			});
			dialog.show();
		});
	},
});
