// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

// ERPNext's till finds the item of a scanned Shelf Tag but does not keep the tag. Note it on the sale, so that the piece
// comes off the right shelf (api/losses.py). Nothing else about the till changes.
{
	const page = frappe.pages["point-of-sale"];
	const load = page.on_page_load;
	page.on_page_load = (wrapper) =>
		frappe.require("point-of-sale.bundle.js", () => {
			const till = window.erpnext.PointOfSale.Controller.prototype;
			const add = till.on_cart_update;
			till.on_cart_update = async function (args) {
				// the search box still holds what was scanned
				const code = String(this.item_selector?.search_field?.get_value() || "")
					.trim()
					.toUpperCase();
				const row = await add.call(this, args);
				if (args.value === "+1" && row?.item_code && /^SH-[0-9A-F]{8}$/.test(code)) {
					const doc = this.frm.doc;
					const tags = JSON.parse(doc.wt_shelf_tags || "{}");
					tags[code] = (tags[code] || 0) + flt(row.conversion_factor || 1);
					doc.wt_shelf_tags = JSON.stringify(tags);
				}
				return row;
			};
			load(wrapper);
		});
}
