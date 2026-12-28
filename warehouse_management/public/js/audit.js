// Signing a submit or a cancel with the user's own password, where WMS Settings ask for it (api/audit.py)
if (!window.wms_signing) {
	window.wms_signing = true; // this file comes with several forms
	const AUDIT_API = "warehouse_management.api.audit.";

	const ask = (frm, action) =>
		new Promise((resolve) => {
			let signed = false;
			const { doctype, name } = frm.doc;
			const dialog = new frappe.ui.Dialog({
				title:
					action === "submit"
						? __("Sign to Submit {0}", [name])
						: __("Sign to Cancel {0}", [name]),
				fields: [
					{
						fieldname: "who",
						fieldtype: "HTML",
						options: `<p>${__("Signed as {0}", [
							`<b>${frappe.utils.escape_html(frappe.session.user_fullname)}</b>`,
						])}</p>`,
					},
					{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
					{
						fieldname: "secret",
						fieldtype: "Password",
						label: __("Your Password"),
						reqd: 1,
						no_strength_check: 1,
					},
				],
				primary_action_label: __("Sign"),
				primary_action: async ({ reason, secret }) => {
					await frappe.call({
						method: AUDIT_API + "sign",
						args: { doctype, name, action, reason, password: secret },
						freeze: true,
					});
					signed = true;
					dialog.hide();
				},
			});
			dialog.onhide = () => {
				dialog.set_value("secret", "");
				resolve(signed);
			};
			dialog.show();
		});

	const sign = (action) => async (frm) => {
		const { doctype, name } = frm.doc;
		const needed = await frappe.xcall(AUDIT_API + "needs_signature", {
			doctype,
			name,
			action,
		});
		if (needed && !(await ask(frm, action))) frappe.validated = false;
	};

	for (const doctype of [
		"Stock Entry",
		"Purchase Receipt",
		"Purchase Invoice",
		"Delivery Note",
		"Sales Invoice",
		"Stock Reconciliation",
		"Cycle Count",
		"Gate Entry",
		"Validation Run",
	])
		frappe.ui.form.on(doctype, {
			before_submit: sign("submit"),
			before_cancel: sign("cancel"),
		});
}
