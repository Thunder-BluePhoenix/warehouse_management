// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.listview_settings["Refill Rule"] = {
	onload(list) {
		list.page.add_action_item(__("Print Shelf Tags"), async () => {
			const names = list.get_checked_items(true);
			for (const rule of names)
				await frappe.xcall("warehouse_management.api.losses.make_tag", { rule });
			window.open(
				frappe.urllib.get_full_url(
					"/api/method/frappe.utils.print_format.download_multi_pdf?doctype=Refill%20Rule&format=WMS%20Shelf%20Tag&no_letterhead=1&name=" +
						encodeURIComponent(JSON.stringify(names))
				)
			);
		});
	},
};
