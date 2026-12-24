// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Validation Run", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus !== 0) return;
		frm.add_custom_button(__("Run the Automatic Tests"), async () => {
			if (frm.is_dirty()) await frm.save();
			await frm.call({ doc: frm.doc, method: "run_tests", freeze: true });
			frm.reload_doc();
		});
	},
});

frappe.ui.form.on("Validation Check", {
	form_render(frm, cdt, cdn) {
		const by_hand = locals[cdt][cdn].kind !== "Automatic";
		for (const field of ["test", "expected", "found", "result"])
			frm.fields_dict.checks.grid.grid_rows_by_docname[cdn].toggle_editable(field, by_hand);
	},
});
