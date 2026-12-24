// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.query_reports["Cost of Space"] = {
	filters: [
		{
			fieldname: "warehouse",
			label: __("Warehouse"),
			fieldtype: "Link",
			options: "Warehouse",
			reqd: 1,
			get_query: () => ({ filters: { is_group: 1 } }),
		},
		{
			fieldname: "days",
			label: __("Earnings of the Last (Days)"),
			fieldtype: "Int",
			default: 90,
		},
	],
};
