// Delivery Trip: the loading plan, a top view of the truck (doctype_js in hooks.py)
frappe.ui.form.on("Delivery Trip", {
	async refresh(frm) {
		if (frm.is_new() || !(frm.doc.delivery_stops || []).some((s) => s.delivery_note)) return;
		const plan = await get_plan(frm);
		if (plan.sizes.length)
			frm.add_custom_button(__("Loading Plan"), () => show_plan(frm, plan));
	},
});

async function get_plan(frm, size) {
	const r = await frappe.call({
		method: "warehouse_management.api.truck.get_plan",
		args: { delivery_trip: frm.doc.name, size },
	});
	return r.message;
}

function show_plan(frm, plan) {
	const dialog = new frappe.ui.Dialog({
		title: __("Loading Plan"),
		size: "large",
		fields: [
			{
				fieldname: "size",
				fieldtype: "Select",
				label: __("Vehicle Size"),
				options: plan.sizes,
				default: plan.size,
				change: async () => {
					const size = dialog.get_value("size");
					if (size && size !== plan.size) draw((plan = await get_plan(frm, size)));
				},
			},
			{ fieldname: "plan", fieldtype: "HTML" },
		],
		primary_action_label: __("Print"),
		primary_action: () => {
			const page = window.open("", "_blank");
			page.document.write(
				`<title>${frm.doc.name}</title><h2>${__("Loading Plan")} ${frm.doc.name}</h2>` +
					dialog.get_field("plan").$wrapper.html()
			);
			page.document.close();
			page.print();
		},
	});
	const draw = (p) => dialog.get_field("plan").$wrapper.html(truck(p));
	draw(plan);
	dialog.show();
}

function truck(p) {
	const esc = frappe.utils.escape_html;
	const long = Math.max(p.length, p.used);
	const colors = ["#2563eb", "#16a34a", "#d97706", "#9333ea", "#0891b2", "#dc2626"];
	const boxes = p.stops
		.map(
			(s) => `<rect x="${s.from}" y="0" width="${Math.max(s.to - s.from, 0.02)}" height="${
				p.width
			}" fill="${colors[s.stop % colors.length]}" fill-opacity=".75"/>
			<text x="${(s.from + s.to) / 2}" y="${p.width / 2}" font-size="${Math.min(
				0.5,
				p.width / 3
			)}" text-anchor="middle" dominant-baseline="middle" fill="#fff">${s.stop}</text>`
		)
		.join("");
	return `${p.warnings
		.map((w) => `<div class="text-danger" style="color:#b91c1c">${esc(w)}</div>`)
		.join("")}
		<div style="display:flex;justify-content:space-between"><b>${__("Cabin")}</b><b>${__(
		"Door"
	)}</b></div>
		<svg viewBox="-0.05 -0.05 ${long + 0.1} ${
		p.width + 0.1
	}" style="width:100%;max-height:220px" role="img" aria-label="${__("The truck from above")}">
			${boxes}<rect x="0" y="0" width="${p.length}" height="${
		p.width
	}" fill="none" stroke="#111" stroke-width=".04"/></svg>
		<p>${__("{0} of {1} m used, {2} kg", [p.used, p.length, p.kg])}</p>
		<p><b>${__("Load in this order")}</b></p>
		<ol>${p.stops
			.map(
				(s) =>
					`<li>${__("Stop {0}", [s.stop])}: ${esc(s.customer || "")} (${esc(
						s.delivery_note
					)}), ${s.volume} m³, ${s.kg} kg</li>`
			)
			.join("")}</ol>`;
}
