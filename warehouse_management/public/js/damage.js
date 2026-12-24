// Report Damage on a Purchase Receipt or a Gate Entry (doctype_js in hooks.py), where WMS Settings enable it
const report_damage = {
	async refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus === 2) return;
		const { doctype, name } = frm.doc;
		const damage = await frappe.xcall("warehouse_management.api.problems.get_damage", {
			doctype,
			name,
		});
		if (frm.doc.name !== name) return; // another one was opened meanwhile
		if (damage.enabled) {
			frm.add_custom_button(__("Report Damage"), () =>
				frappe.require("/assets/warehouse_management/js/wm_desk.js", () =>
					window.wm.report_problem(
						{
							location: damage.location,
							items: damage.items,
							reference_doctype: doctype,
							reference_name: name,
						},
						() => frm.reload_doc()
					)
				)
			);
		}
		if (damage.reports) {
			frm.add_custom_button(__("Damage Reports ({0})", [damage.reports]), () =>
				frappe.set_route("List", "Warehouse Problem", {
					reference_doctype: doctype,
					reference_name: name,
				})
			);
		}
	},
};
frappe.ui.form.on("Purchase Receipt", report_damage);
frappe.ui.form.on("Gate Entry", report_damage);
