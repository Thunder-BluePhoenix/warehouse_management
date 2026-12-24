// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Refill Rule", {
	setup(frm) {
		frm.set_query("item_code", () => ({
			filters: { is_stock_item: 1, has_variants: 0, disabled: 0 },
		}));
		frm.set_query("warehouse", () => ({
			filters: { wt_warehouse_type: "Level", is_group: 0, disabled: 0 },
		}));
	},
});
