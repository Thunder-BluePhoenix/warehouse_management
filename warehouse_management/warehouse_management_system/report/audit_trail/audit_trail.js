// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.query_reports["Audit Trail"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -30),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{ fieldname: "user", label: __("User"), fieldtype: "Link", options: "User" },
		{
			fieldname: "document_type",
			label: __("Document Type"),
			fieldtype: "Link",
			options: "DocType",
		},
		{ fieldname: "document", label: __("Document"), fieldtype: "Data" },
		{ fieldname: "text", label: __("Item, Batch or Place"), fieldtype: "Data" },
	],
	onload(report) {
		report.page.add_inner_button(__("Check the Chain"), async () => {
			const { message } = await frappe.call({
				method: "warehouse_management.api.audit.verify",
				freeze: true,
			});
			frappe.msgprint({
				title: message.ok
					? __("The trail is complete")
					: __("The trail was tampered with"),
				indicator: message.ok ? "green" : "red",
				message: message.ok
					? `${__("{0} entries, none missing or changed.", [
							message.entries,
					  ])}<br><br>${__("Last checksum: {0}", [
							`<code>${message.last || "-"}</code>`,
					  ])}<br>${__(
							"Keep it outside this system, on paper for example: the same entry must still have it at the next check."
					  )}`
					: frappe.utils.escape_html(message.broken),
			});
		});
	},
};
