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
	async refresh(frm) {
		if (frm.is_new()) return;
		const on = await frappe.xcall("warehouse_management.api.losses.has_tags", {
			warehouse: frm.doc.warehouse,
		});
		if (!on) return;
		frm.add_custom_button(__("Print Shelf Tag"), async () => {
			await frappe.xcall("warehouse_management.api.losses.make_tag", { rule: frm.doc.name });
			await frm.reload_doc();
			window.open(
				frappe.urllib.get_full_url(
					"/printview?doctype=Refill%20Rule&format=WMS%20Shelf%20Tag&no_letterhead=1&name=" +
						encodeURIComponent(frm.doc.name)
				)
			);
		});
	},
});
