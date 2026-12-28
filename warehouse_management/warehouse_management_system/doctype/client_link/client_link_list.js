// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.listview_settings["Client Link"] = {
	onload(list) {
		// a link is only made by new_link, so nobody may "create" one and the list hides its own button;
		// it draws the button again after every refresh and selection
		const new_link = () =>
			frappe.prompt(
				[
					{
						fieldname: "customer",
						fieldtype: "Link",
						options: "Customer",
						label: __("Client"),
						reqd: 1,
					},
					{
						fieldname: "company",
						fieldtype: "Link",
						options: "Company",
						label: __("Company"),
						default: frappe.defaults.get_user_default("Company"),
						reqd: 1,
					},
					{
						fieldname: "warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("Only in Warehouse"),
					},
					{
						fieldname: "days",
						fieldtype: "Int",
						label: __("Works For (Days)"),
						description: __("Left empty: as in WMS Settings."),
					},
				],
				async (values) => {
					const r = await frappe.call({
						method: "warehouse_management.api.clients.new_link",
						args: values,
					});
					frappe.msgprint({
						title: __("Copy this link now"),
						message: `<p>${__(
							"It is shown only once. Whoever has it can see this client's stock."
						)}</p>
							<input class="form-control" readonly value="${frappe.utils.escape_html(
								r.message.url
							)}" onclick="this.select()">`,
					});
					list.refresh();
				},
				__("New Link")
			);

		list.set_primary_action = () => list.page.set_primary_action(__("New Link"), new_link);
		list.set_primary_action();
	},
};
