// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.listview_settings["Shelf Check"] = {
	add_fields: ["difference"],
	get_indicator: (doc) =>
		doc.difference < 0
			? [__("Missing"), "red", "difference,<,0"]
			: [__("More than expected"), "blue", "difference,>,0"],
};
