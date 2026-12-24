// Desk dialogs shared by the Warehouse form and the 3D viewer. Loaded on demand with frappe.require.
(function () {
	const wm = frappe.provide("wm");
	const API = "warehouse_management.api.warehouse_3d.";
	const PROBLEMS_API = "warehouse_management.api.problems.";

	// Report a problem at a place ({location}), or damaged goods on a receipt ({location, reference_doctype,
	// reference_name, items}), with photos. The report is saved first, so a photo that fails never loses it.
	wm.report_problem = async function (about, after) {
		const form = await frappe.xcall(PROBLEMS_API + "get_report_form", {
			location: about.location,
		});
		const damage = !!about.reference_name;
		const dialog = new frappe.ui.Dialog({
			title: damage
				? __("Damage on {0}", [about.reference_name])
				: __("Problem at {0}", [about.location]),
			fields: [
				{
					fieldname: "problem_type",
					fieldtype: "Select",
					label: __("What Is Wrong"),
					options: form.types,
					default:
						damage && form.types.includes("Damaged goods")
							? "Damaged goods"
							: form.types[0],
					reqd: 1,
				},
				...(damage
					? [
							{
								fieldname: "item_code",
								fieldtype: "Select",
								label: __("Item"),
								options: ["", ...about.items],
								default: about.items.length === 1 ? about.items[0] : "",
							},
					  ]
					: []),
				{ fieldname: "photos", fieldtype: "HTML" },
				{ fieldname: "description", fieldtype: "Small Text", label: __("Note") },
				{
					fieldname: "assigned_to",
					fieldtype: "Link",
					options: "User",
					label: __("Who Fixes It"),
					default: form.assigned_to,
				},
			],
			primary_action_label: __("Report"),
			async primary_action(values) {
				dialog.disable_primary_action();
				let name;
				try {
					name = await frappe.xcall(PROBLEMS_API + "report", {
						...values,
						location: about.location,
						reference_doctype: about.reference_doctype,
						reference_name: about.reference_name,
					});
				} finally {
					dialog.enable_primary_action();
				}
				dialog.hide();
				const failed = await upload_photos(name, $photos[0].files);
				const link = frappe.utils.get_form_link("Warehouse Problem", name, true);
				if (failed.length) {
					frappe.msgprint({
						title: __("Some photos are missing"),
						indicator: "orange",
						message: __("{0} is saved, but without: {1}. Add them on the report.", [
							link,
							failed.map(frappe.utils.escape_html).join(", "),
						]),
					});
				} else {
					frappe.show_alert({
						message: __("Reported: {0}", [link]),
						indicator: "green",
					});
				}
				if (after) after(name);
			},
		});
		// jpeg, png and webp only: an iPhone then sends its photos as jpeg, which every browser can show
		dialog.fields_dict.photos.$wrapper.html(
			`<div class="form-group"><label class="control-label" for="wm-photos">${__(
				"Photos"
			)}</label>
			<input id="wm-photos" type="file" accept="image/jpeg,image/png,image/webp" multiple></div>`
		);
		const $photos = dialog.fields_dict.photos.$wrapper.find("input");
		dialog.show();
	};

	// one after the other: a phone on a warehouse network; gives back the names that failed
	async function upload_photos(name, files) {
		const failed = [];
		for (const file of files) {
			const body = new FormData();
			body.append("file", file, file.name);
			body.append("is_private", 1);
			body.append("optimize", 1);
			body.append("doctype", "Warehouse Problem");
			body.append("docname", name);
			const sent = await fetch("/api/method/upload_file", {
				method: "POST",
				headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
				body,
			}).catch(() => null);
			if (!sent || !sent.ok) failed.push(file.name);
		}
		return failed;
	}

	// Split a storage Level: a new area beside it, what remains of the original, and stock to carry over.
	wm.split_area = async function (warehouse, after) {
		const [detail, items] = await Promise.all([
			frappe.call(API + "get_warehouse_detail", { warehouse }).then((r) => r.message),
			frappe.call(API + "get_level_items", { warehouse }).then((r) => r.message || []),
		]);
		const own = items.filter((it) => !it.t); // tote contents move with the tote, not here
		const area = (detail.wt_length || 0) * (detail.wt_breadth || 0);
		// suggest the new area's weight limit from its share of the original's area
		const suggest = () => {
			const part = (dialog.get_value("length") || 0) * (dialog.get_value("breadth") || 0);
			if (area && part && detail.wt_max_weight_kg) {
				dialog.set_value(
					"max_weight_kg",
					Math.round((detail.wt_max_weight_kg * part) / area)
				);
			}
		};
		const dialog = new frappe.ui.Dialog({
			title: __("Split {0}", [detail.warehouse_name]),
			fields: [
				{
					fieldname: "new_name",
					fieldtype: "Data",
					label: __("New Area Name"),
					reqd: 1,
					default: detail.warehouse_name + " B",
				},
				{ fieldtype: "Section Break", label: __("New Area") },
				{
					fieldname: "length",
					fieldtype: "Float",
					label: __("Length"),
					onchange: suggest,
				},
				{
					fieldname: "breadth",
					fieldtype: "Float",
					label: __("Breadth"),
					onchange: suggest,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "max_weight_kg",
					fieldtype: "Float",
					label: __("Max Weight (kg)"),
					description:
						area && detail.wt_max_weight_kg
							? __("Suggested from its share of the area")
							: "",
				},
				{
					fieldtype: "Section Break",
					label: __("What Remains of {0}", [detail.warehouse_name]),
				},
				{
					fieldname: "keep_length",
					fieldtype: "Float",
					label: __("Length"),
					default: detail.wt_length,
				},
				{
					fieldname: "keep_breadth",
					fieldtype: "Float",
					label: __("Breadth"),
					default: detail.wt_breadth,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "keep_max_weight_kg",
					fieldtype: "Float",
					label: __("Max Weight (kg)"),
					default: detail.wt_max_weight_kg,
				},
				{
					fieldtype: "Section Break",
					label: __("Move Stock to the New Area"),
					hidden: !own.length,
				},
				{
					fieldname: "moves",
					fieldtype: "Table",
					cannot_add_rows: true,
					in_place_edit: true,
					hidden: !own.length,
					data: own.map((it) => ({
						item_code: it.c,
						available: it.a,
						uom: it.u,
						qty: 0,
					})),
					fields: [
						{
							fieldname: "item_code",
							fieldtype: "Link",
							options: "Item",
							label: __("Item"),
							in_list_view: 1,
							read_only: 1,
						},
						{
							fieldname: "available",
							fieldtype: "Float",
							label: __("Here Now"),
							in_list_view: 1,
							read_only: 1,
						},
						{ fieldname: "uom", fieldtype: "Data", label: __("UOM"), read_only: 1 },
						{
							fieldname: "qty",
							fieldtype: "Float",
							label: __("Move"),
							in_list_view: 1,
						},
					],
				},
			],
			primary_action_label: __("Split"),
			primary_action(values) {
				frappe
					.call({
						method: API + "split_area",
						args: {
							warehouse,
							new_name: values.new_name,
							length: values.length || 0,
							breadth: values.breadth || 0,
							max_weight_kg: values.max_weight_kg || 0,
							keep: {
								length: values.keep_length || 0,
								breadth: values.keep_breadth || 0,
								max_weight_kg: values.keep_max_weight_kg || 0,
							},
							moves: (values.moves || []).filter((m) => m.qty > 0),
						},
						freeze: true,
					})
					.then((r) => {
						dialog.hide();
						frappe.show_alert({
							message: __("Created {0}", [r.message.name]),
							indicator: "green",
						});
						if (after) after(r.message);
					});
			},
		});
		dialog.show();
	};

	// Build a rack layout under a Floor or Zone: bays x rows of slots, tiers of levels, named by pattern.
	wm.generate_locations = function (parent, after) {
		const values = () => dialog.get_values(true) || {};
		const preview = frappe.utils.debounce(() => {
			const v = values();
			if (!v.bays || !v.tiers || !v.rows) return;
			frappe
				.call({
					method: API + "generate_locations",
					args: { parent, ...v, preview: 1 },
					error: () => dialog.set_df_property("preview", "options", ""),
				})
				.then((r) => {
					const p = r.message;
					dialog.set_df_property(
						"preview",
						"options",
						`<div class="text-muted">${__(
							"{0} slots, {1} levels ({2} new), e.g. {3}",
							[
								p.slots,
								p.levels,
								p.new_levels,
								p.sample.map(frappe.utils.escape_html).join(", "),
							]
						)}</div>`
					);
				});
		}, 400);
		const dialog = new frappe.ui.Dialog({
			title: __("Generate Locations"),
			fields: [
				{
					fieldname: "bays",
					fieldtype: "Data",
					label: __("Bays"),
					default: "A-D",
					reqd: 1,
					description: __("A range or a list, e.g. A-D or A,B,F"),
					onchange: preview,
				},
				{
					fieldname: "tiers",
					fieldtype: "Int",
					label: __("Tiers (levels per slot)"),
					default: 5,
					reqd: 1,
					onchange: preview,
				},
				{
					fieldname: "rows",
					fieldtype: "Int",
					label: __("Rows per bay"),
					default: 20,
					reqd: 1,
					onchange: preview,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "level_pattern",
					fieldtype: "Data",
					label: __("Level Name"),
					default: "{bay}{tier}{row:02d}",
					description: __("A120 = bay A, tier 1, row 20"),
					onchange: preview,
				},
				{
					fieldname: "slot_pattern",
					fieldtype: "Data",
					label: __("Slot Name"),
					default: "{bay}-{row:02d}",
					onchange: preview,
				},
				{ fieldname: "uom", fieldtype: "Link", options: "UOM", label: __("Capacity UOM") },
				{ fieldname: "capacity", fieldtype: "Float", label: __("Capacity per Level") },
				{ fieldtype: "Section Break" },
				{ fieldname: "preview", fieldtype: "HTML" },
			],
			primary_action_label: __("Generate"),
			primary_action(v) {
				frappe
					.call({
						method: API + "generate_locations",
						args: { parent, ...v },
						freeze: true,
						freeze_message: __("Creating locations..."),
					})
					.then((r) => {
						dialog.hide();
						const res = r.message;
						frappe.show_alert({
							message: res.queued
								? __("Creating {0} levels in the background", [res.new_levels])
								: __("Created {0} slots and {1} levels ({2} already existed)", [
										res.slots,
										res.levels,
										res.skipped,
								  ]),
							indicator: "green",
						});
						if (after) after(res);
					});
			},
		});
		dialog.show();
		preview();
	};
})();
