// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.ui.form.on("Layout Trial", {
	setup(frm) {
		frm.set_query("floor", () => ({ filters: { wt_warehouse_type: "Floor" } }));
	},
	refresh: (frm) => frm.trigger("draw"),
	aisle: (frm) => frm.trigger("draw"),
	aisle_today: (frm) => frm.trigger("draw"),
	draw: frappe.utils.debounce(async (frm) => {
		const $at = frm.get_field("result").$wrapper;
		if (frm.is_new())
			return $at.html(`<p class="text-muted">${__("Save to copy the floor.")}</p>`);
		const { message } = await frm.call("compare");
		if (message) $at.html(render(message));
	}, 300),
});
const redraw = (frm) => frm.trigger("draw");
frappe.ui.form.on("Layout Trial Row", {
	bays: redraw,
	tiers: redraw,
	bay_width: redraw,
	bay_depth: redraw,
	capacity: redraw,
	uom: redraw,
	max_kg: redraw,
	row_label: redraw,
	racks_remove: redraw,
});

function render({ today, trial }) {
	const units = [...new Set([...Object.keys(today.capacity), ...Object.keys(trial.capacity)])];
	const lines = [
		[__("Bays"), today.bays, trial.bays],
		[__("Levels"), today.levels, trial.levels],
		[__("Floor space (m²)"), today.area, trial.area],
		[__("Weight limit (kg)"), today.kg, trial.kg],
		...units.map((u) => [
			__("Capacity ({0})", [frappe.utils.escape_html(u)]),
			today.capacity[u] || 0,
			trial.capacity[u] || 0,
		]),
	];
	const number = (n) => format_number(n, null, n % 1 ? 1 : 0);
	const change = (a, b) =>
		a ? `${b >= a ? "+" : ""}${Math.round((b / a - 1) * 100)}%` : b ? __("new") : "";
	return `<table class="table table-bordered"><tr><th></th><th>${__("Today")}</th><th>${__(
		"Trial"
	)}</th><th>${__("Change")}</th></tr>
		${lines
			.map(
				([label, a, b]) =>
					`<tr><td>${label}</td><td>${number(a)}</td><td>${number(b)}</td><td>${change(
						a,
						b
					)}</td></tr>`
			)
			.join("")}</table>
		<div class="row"><div class="col-sm-6">${plan(__("Today"), today)}</div>
		<div class="col-sm-6">${plan(__("Trial"), trial)}</div></div>`;
}

// each row from above; the darker, the more levels
function plan(title, side) {
	const long = Math.max(1, ...side.rows.map((r) => r.long));
	let y = 0;
	const boxes = side.rows
		.map((r) => {
			const wide = r.long / Math.max(r.bays, 1);
			const bays = Array.from(
				{ length: Math.min(r.bays, 200) },
				(_, i) =>
					`<rect x="${i * wide}" y="${y}" width="${wide * 0.94}" height="${
						r.deep
					}" fill="#2563eb" fill-opacity="${Math.min(0.2 + r.tiers * 0.12, 1)}"/>`
			).join("");
			y += r.deep + 1;
			return bays;
		})
		.join("");
	return `<b>${title}</b><svg viewBox="0 0 ${long} ${
		y || 1
	}" style="width:100%;max-height:260px" role="img" aria-label="${title}">${boxes}</svg>`;
}
