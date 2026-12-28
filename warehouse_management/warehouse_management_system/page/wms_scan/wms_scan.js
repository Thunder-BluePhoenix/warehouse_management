/* WMS Scan: put away, move totes, refill, pick, sort, pack, hand over to couriers, take back returns, count, check shop shelves, look up history, report a problem and open the map by
   scanning; with a practice mode on demo stock. Works with a hardware scanner (types the code and
   presses Enter) or the phone camera (the scan icon in the input). All the rules run on the server. */
frappe.pages["wms-scan"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("WMS Scan"),
		single_column: true,
	});
	wrapper.wms_scan = new WmsScan(page);
};
frappe.pages["wms-scan"].on_page_show = (wrapper) => wrapper.wms_scan.show();

const WMS_API = "warehouse_management.api.scan.";
const REFILL_API = "warehouse_management.api.refill.";
const WAVE_API = "warehouse_management.api.wave.";
const HISTORY_API = "warehouse_management.api.history.";
const COUNTS_API = "warehouse_management.api.counts.";
const TASKS_API = "warehouse_management.api.tasks.";
const PRODUCTION_API = "warehouse_management.api.production.";
const TOOLS_API = "warehouse_management.api.tools.";
const OFFLINE_API = "warehouse_management.api.offline.";
const RETURNS_API = "warehouse_management.api.returns.";
const COURIERS_API = "warehouse_management.api.couriers.";
const SHOP_API = "warehouse_management.api.shop.";
const YARD_API = "warehouse_management.api.yard.";
const PRACTICE_API = "warehouse_management.api.practice.";

class WmsScan {
	constructor(page) {
		this.page = page;
		this.reset();
		this.$body = $(`
			<div class="wms-scan">
				<div class="wms-offline"></div>
				<div class="wms-practice"></div>
				<div class="wms-input"></div>
				<div class="wms-qty"></div>
				<div class="wms-prompt"></div>
				<div class="wms-list"></div>
			</div>
		`).appendTo(page.body);
		this.add_style();

		this.mode_field = page.add_field({
			fieldname: "mode",
			fieldtype: "Select",
			label: __("Task"),
			options: this.tasks(),
			default: "putaway",
			change: () => this.set_mode(this.mode_field.get_value()),
		});
		this.source_field = page.add_field({
			fieldname: "source",
			fieldtype: "Link",
			options: "Warehouse",
			label: __("From Warehouse"),
			get_query: () => ({ filters: { is_group: 0, disabled: 0, ...this.demo_only() } }),
		});
		this.pick_field = page.add_field({
			fieldname: "pick_list",
			fieldtype: "Link",
			options: "Pick List",
			label: __("Pick List"),
			get_query: () => ({ filters: { docstatus: 0, ...this.demo_only() } }),
			change: () => this.load_pick(),
		});
		this.wave_field = page.add_field({
			fieldname: "wave",
			fieldtype: "Link",
			options: "Pick List",
			label: __("Picked Wave"),
			get_query: () => ({
				filters: {
					docstatus: 1,
					purpose: "Delivery",
					status: ["!=", "Completed"],
					...this.demo_only(),
				},
			}),
			change: () => this.load_sort(),
		});
		this.pack_field = page.add_field({
			fieldname: "delivery_note",
			fieldtype: "Link",
			options: "Delivery Note",
			label: __("Delivery Note"),
			get_query: () => ({ filters: { docstatus: 0, ...this.demo_only() } }),
			change: () => this.load_pack(),
		});
		this.count_field = page.add_field({
			fieldname: "cycle_count",
			fieldtype: "Link",
			options: "Cycle Count",
			label: __("Cycle Count"),
			get_query: () => ({
				filters: { docstatus: 0, status: "Counting", ...this.demo_only() },
			}),
			change: () => this.load_count(),
		});

		this.work_field = page.add_field({
			fieldname: "work_order",
			fieldtype: "Link",
			options: "Work Order",
			label: __("Work Order"),
			get_query: () => ({
				filters: {
					docstatus: 1,
					status: ["in", ["Not Started", "In Process"]],
					...this.demo_only(),
				},
			}),
			change: () => this.load_material(),
		});
		this.area_field = page.add_field({
			fieldname: "area",
			fieldtype: "Link",
			options: "Warehouse",
			label: __("Area"),
			get_query: () => ({ filters: { is_group: 1, disabled: 0, ...this.demo_only() } }),
			change: () =>
				((
					{ count: this.load_count, tasks: this.load_todo, shelf: this.load_checks }[
						this.mode
					] || this.load_refill
				).call(this)),
		});

		this.code = frappe.ui.form.make_control({
			parent: this.$body.find(".wms-input"),
			df: {
				fieldname: "code",
				fieldtype: "Data",
				options: "Barcode",
				placeholder: __("Scan or type a code, then Enter"),
				// the camera scanner sets the value: treat it like a scan
				change: () => {
					const v = this.code.get_value();
					if (v && !this.typing) this.scan(v);
				},
			},
			render_input: true,
		});
		this.queue = []; // scans that came in while an earlier one was still being handled
		this.code.$input.on("keydown", (e) => {
			const code = this.code.$input.val();
			// a scanner types the code and ends it with Enter, or with Tab
			const end = e.key === "Enter" || (e.key === "Tab" && !e.shiftKey && code);
			this.typing = !end;
			if (end) {
				e.preventDefault();
				this.scan(code);
			}
		});
		$(document).on("keydown.wms_scan", (e) => this.catch_scan(e));
		$(document).on(
			"hidden.bs.modal.wms_scan",
			() => this.$body.is(":visible") && this.focus()
		);
		this.qty = frappe.ui.form.make_control({
			parent: this.$body.find(".wms-qty"),
			df: { fieldname: "qty", fieldtype: "Float", label: __("Qty"), default: 1 },
			render_input: true,
		});
		this.qty.set_value(1);
		this.qty.$input.on("keydown", (e) => this.qty_key(e));

		// the network going away or coming back switches by itself
		window.addEventListener("offline", () => this.go_offline());
		window.addEventListener("online", () => this.offline && this.go_online());

		this.default_source();
		this.set_mode("putaway");
	}

	// ── without a network (api/offline.py) ─────────────
	// The codes to recognise and the work not sent yet stay on this device, per user.
	stored(what) {
		return `wms_offline_${what}:${frappe.session.user}`;
	}

	jobs() {
		return JSON.parse(localStorage.getItem(this.stored("jobs")) || "[]");
	}

	keep_jobs(jobs) {
		localStorage.setItem(this.stored("jobs"), JSON.stringify(jobs));
	}

	async load_codes() {
		if (!navigator.onLine) return;
		const r = await frappe.call({ method: OFFLINE_API + "get_pack" });
		try {
			localStorage.setItem(this.stored("pack"), JSON.stringify(r.message));
			this.pack_ready = true;
		} catch (e) {
			frappe.show_alert({
				message: __("Not enough room on this device to scan without a network."),
				indicator: "orange",
			});
		}
	}

	go_offline() {
		if (this.offline || this.practice || !this.on || !this.on.offline) return;
		const pack = localStorage.getItem(this.stored("pack"));
		if (!pack)
			return this.fail(__("This device was not prepared for work without a network."));
		this.offline = { ...JSON.parse(pack), count: this.count }; // only the count that is open
		if (!["putaway", "move", "count"].includes(this.mode))
			this.mode_field.set_value("putaway");
		this.render();
		this.focus();
	}

	async go_online() {
		if (this.sending) return;
		this.sending = true;
		try {
			while (this.jobs().some((j) => !j.error)) {
				const part = this.jobs()
					.filter((j) => !j.error)
					.slice(0, 20);
				const r = await frappe.call({
					method: OFFLINE_API + "sync",
					args: { jobs: part.map(({ id, task, args, at }) => ({ id, task, args, at })) },
				});
				// what was scanned meanwhile is in the list too: read it again
				this.keep_jobs(
					this.jobs()
						.filter((j) => !(r.message[j.id] && r.message[j.id].done))
						.map((j) => ({ ...j, ...(r.message[j.id] || {}) }))
				);
			}
			this.offline = null;
			await this.load_codes();
			if (this.mode === "count") await this.load_count();
		} finally {
			this.sending = false;
			this.render();
		}
	}

	// the calls of the three tasks that work without a network
	async call(method, args) {
		if (!this.offline) return frappe.call({ method: WMS_API + method, args });
		if (method === "resolve") return { message: this.resolve_here(args.code) };
		if (method === "suggest_putaway") return {};
		if (method === "get_count") return { message: this.count };
		if (method === "record_count") this.count_here(args);
		this.keep_jobs([
			...this.jobs(),
			{
				id: crypto.randomUUID ? crypto.randomUUID() : frappe.utils.get_random(32),
				task: method,
				args,
				at: frappe.datetime.now_datetime(),
			},
		]);
		if (method === "move_tote") this.offline.totes[args.storage_bin][1] = args.location;
		return { message: { to: args.location, stock_entry: __("kept on this device") } };
	}

	resolve_here(code) {
		const p = this.offline;
		const own = (map) => (Object.hasOwn(map, code) ? map[code] : undefined);
		if (own(p.totes)) {
			const [warehouse, location] = p.totes[code];
			return { kind: "tote", code, label: code, warehouse, location };
		}
		const same = Object.keys(p.levels).filter((n) => p.levels[n] === code);
		const level = own(p.levels) ? code : same.length === 1 ? same[0] : null;
		if (level)
			return {
				kind: "location",
				code: level,
				label: p.levels[level],
				warehouse: level,
				location: level,
			};
		const item = (item_code) => {
			const [item_name, uom, has_serial_no, has_batch_no] = p.items[item_code];
			return { item_code, item_name, uom, has_serial_no, has_batch_no };
		};
		if (own(p.serials))
			return { kind: "serial", code, serial_no: code, ...item(p.serials[code]) };
		if (own(p.batches))
			return { kind: "batch", code, batch_no: code, ...item(p.batches[code]) };
		const item_code = own(p.barcodes) || (own(p.items) && code);
		if (item_code) return { kind: "item", code: item_code, ...item(item_code) };
		this.fail(__("{0} is not known on this device. Scan it again with a network.", [code]));
		throw new Error("unknown code");
	}

	count_here({ code, warehouse, qty }) {
		const s = this.resolve_here(code);
		const rows = this.count.rows;
		let row = rows.find(
			(r) =>
				r.warehouse === warehouse &&
				r.item_code === s.item_code &&
				(r.batch_no || null) === (s.batch_no || null)
		);
		if (!row)
			rows.push(
				(row = { warehouse, item_code: s.item_code, batch_no: s.batch_no, counted_qty: 0 })
			);
		row.counted_qty = (row.counted ? row.counted_qty : 0) + (s.serial_no ? 1 : qty);
		row.counted = 1;
	}

	render_offline(esc) {
		const $box = this.$body.find(".wms-offline").empty();
		this.$body.find(".wms-practice").toggle(!this.offline); // it needs a network
		if (!this.on || (!this.on.offline && !this.jobs().length)) return;
		const jobs = this.jobs();
		const wait = jobs.filter((j) => !j.error).length;
		const failed = jobs.filter((j) => j.error);
		$box.toggleClass("on", !!this.offline || !!failed.length);
		if (this.offline)
			$box.append(`<b>${__("NO NETWORK")}</b> · ${__("{0} waiting to be sent", [wait])} `);
		else if (wait) $box.append(`${__("{0} waiting to be sent", [wait])} `);
		if (this.offline || wait)
			$(`<button class="btn btn-xs btn-primary">${__("Send Now")}</button>`)
				.on("click", () => this.go_online())
				.appendTo($box);
		else if (this.pack_ready && !this.practice)
			$(`<button class="btn btn-xs btn-default">${__("Work without a network")}</button>`)
				.on("click", () => this.go_offline())
				.appendTo($box);
		const names = {
			putaway: __("Put away"),
			move_tote: __("Move tote"),
			record_count: __("Count"),
		};
		for (const j of failed) {
			const what = j.args.lines
				? j.args.lines.map((l) => `${l.item_code} x ${l.qty} → ${l.target}`).join(", ")
				: `${j.args.storage_bin || j.args.code} → ${j.args.location || j.args.warehouse}`;
			const $row = $(
				`<div class="text-danger">${names[j.task]}: ${esc(what)}<br>${esc(j.error)} </div>`
			).appendTo($box);
			const change = (jobs) => {
				this.keep_jobs(jobs);
				this.render();
			};
			$(`<button class="btn btn-xs btn-default">${__("Try Again")}</button>`)
				.on("click", () => {
					change(this.jobs().map((k) => (k.id === j.id ? { ...k, error: null } : k)));
					this.go_online();
				})
				.appendTo($row);
			$(`<button class="btn btn-xs btn-default">${__("Remove")}</button>`)
				.on("click", () =>
					frappe.confirm(__("Remove this scan? It was not recorded."), () =>
						change(this.jobs().filter((k) => k.id !== j.id))
					)
				)
				.appendTo($row);
		}
	}

	async default_source() {
		const { message } = await frappe.db.get_value(
			"WMS Settings",
			{ is_default: 1 },
			"default_putaway_source"
		);
		const wh = message && message.default_putaway_source;
		if (wh && !this.practice && !this.source_field.get_value())
			this.source_field.set_value(wh);
	}

	tasks(on = {}) {
		return [
			...(on.tasks ? [{ value: "tasks", label: __("What is next?") }] : []),
			{ value: "putaway", label: __("Put away") },
			{ value: "move", label: __("Move tote") },
			...(on.refill ? [{ value: "refill", label: __("Refill") }] : []),
			{ value: "pick", label: __("Pick") },
			...(on.sort ? [{ value: "sort", label: __("Sort") }] : []),
			{ value: "pack", label: __("Pack") },
			...(on.couriers ? [{ value: "couriers", label: __("Courier parcels") }] : []),
			...(on.returns ? [{ value: "returns", label: __("Take back a return") }] : []),
			{ value: "count", label: __("Count") },
			...(on.shelf ? [{ value: "shelf", label: __("Check a shelf") }] : []),
			...(on.production ? [{ value: "production", label: __("Issue to production") }] : []),
			...(on.tools ? [{ value: "tools", label: __("Lend or take back") }] : []),
			...(on.vehicle ? [{ value: "vehicle", label: __("Vehicle") }] : []),
			...(on.history ? [{ value: "history", label: __("Where did it go?") }] : []),
			...(on.see ? [{ value: "see", label: __("Show on the map") }] : []),
			...(on.problem ? [{ value: "problem", label: __("Report a problem") }] : []),
		];
	}

	// Another page can open a task: frappe.route_options = { task: "pick", pick_list }
	async show() {
		const { task, pick_list, location: place } = frappe.route_options || {};
		frappe.route_options = null;
		// they are in the address too: a reload must not reopen a pick that is finished by then
		if (task) history.replaceState(null, "", location.pathname);
		await this.load_tasks();
		if (!task) return;
		if (this.practice) await this.stop_practice(); // what another page asks for is real work
		if (task !== "problem") return this.open_task(task, pick_list);
		this.mode_field.set_value(task);
		if (place) this.report_problem(place);
	}

	open_task(task, pick_list) {
		this.mode_field.set_value(task);
		(task === "sort" ? this.wave_field : this.pick_field).set_value(pick_list);
	}

	// Offered only while some WMS Settings has them enabled; the server checks each warehouse's own
	async load_tasks() {
		const count = (field) =>
			frappe.db.count("WMS Settings", {
				filters: {
					[field]: 1,
					...(field === "enable_practice_mode" ? { is_default: 1 } : {}),
				},
			});
		const flags = {
			refill: "enable_replenishment",
			sort: "enable_wave_picking",
			history: "enable_item_history",
			see: "enable_scan_to_see",
			problem: "enable_problem_pins",
			offline: "enable_offline_scan",
			expiry: "enable_expiry_view", // said with every batch
			tasks: "enable_task_queue",
			tools: "enable_tool_store",
			returns: "enable_returns",
			couriers: "enable_courier_labels",
			vehicle: "enable_vehicle_yard",
			production: "enable_production_issue",
			shelf: "enable_shelf_stock",
			suggest: "enable_count_suggestions", // part of the Count task
			practice: "enable_practice_mode", // a switch over every task
		};
		const counts = await Promise.all(Object.values(flags).map(count));
		const on = Object.fromEntries(Object.keys(flags).map((task, i) => [task, counts[i] > 0]));
		if (JSON.stringify(on) === JSON.stringify(this.on)) return;
		this.on = on;
		if (this.practice && !on.practice) await this.stop_practice();
		if (on.offline) this.load_codes().then(() => this.render());
		const mode = this.mode in on && !on[this.mode] ? "putaway" : this.mode;
		this.mode_field.df.options = this.tasks(on);
		this.mode_field.refresh();
		this.mode_field.set_value(mode);
		if (this.mode === "count") this.set_mode("count"); // with or without suggestions now
		this.render();
	}

	// ── practice: every task on the demo warehouse (api/practice.py) ──
	async start_practice() {
		const r = await frappe.call({ method: PRACTICE_API + "get_practice" });
		this.practice = r.message;
		this.qr = {};
		await this.switch_place(this.practice.source, this.practice.building);
	}

	async stop_practice() {
		this.practice = null;
		await this.switch_place("", "");
		this.default_source();
	}

	// real work and practice never share a document
	async switch_place(source, area) {
		for (const field of [
			this.pick_field,
			this.wave_field,
			this.pack_field,
			this.count_field,
			this.work_field,
			this.area_field,
			this.source_field,
		])
			await field.set_value("");
		await this.source_field.set_value(source);
		await this.area_field.set_value(area);
		this.set_mode(this.mode);
		this.focus();
	}

	demo_only() {
		return this.practice ? { company: this.practice.company } : {};
	}

	area() {
		return this.area_field.get_value() || (this.practice && this.practice.building) || null;
	}

	// the lists offer only demo documents while practising; this is for a name that was typed in
	async may_open(doctype, name) {
		if (!this.practice || !name) return true;
		const { message } = await frappe.db.get_value(doctype, name, "company");
		if (message && message.company === this.practice.company) return true;
		this.fail(__("{0} is real work. Stop practising to open it.", [name]));
		return false;
	}

	// what to do now, and the code to scan for it (none when a button is next)
	next_step() {
		const p = this.practice;
		if (this.mode === "putaway") {
			if (this.item) {
				const to = this.item.suggestion && this.item.suggestion.code;
				return [__("Take it to this place and scan the rack label."), to || p.level];
			}
			if (this.lines.length) return [__("Press Post: the goods are booked onto the rack.")];
			if (!p.item)
				return [
					__("Everything is put away. Make the demo warehouse again to start over."),
				];
			return [
				__("Goods have arrived. Type how many you hold in Qty, then scan them."),
				p.item,
			];
		}
		if (this.mode === "move") {
			if (!this.tote) return [__("Pick up a tote: scan its label."), p.tote];
			return [
				__("Put it down on this level and scan the rack label."),
				p.tote_levels.find((l) => l !== this.tote.location),
			];
		}
		if (this.mode === "refill") {
			const moves = (this.refill && this.refill.moves) || [];
			if (this.hand)
				return [__("Bring it to the picking level and scan that."), this.hand.move.target];
			const here = this.at && moves.find((m) => m.source === this.at.warehouse);
			if (here)
				return [__("Take the goods and scan them."), here.batch_no || here.item_code];
			if (moves.length)
				return [
					__("Go to the reserve stock and scan it."),
					moves[0].tote || moves[0].source,
				];
			return [__("No picking level needs a refill.")];
		}
		if (this.mode === "pick") {
			if (!this.pick) return [__("Three customers are waiting."), null, __("Start a Pick")];
			const next = this.pick.rows.find((r) => r.picked < r.qty);
			if (!next) return [__("Everything is in the trolley: press Finish Pick.")];
			if (!this.at || this.at.warehouse !== next.warehouse)
				return [__("Walk to this place and scan it."), next.tote || next.warehouse];
			return [
				__("Type {0} in Qty, then scan the item.", [next.qty - next.picked]),
				next.batch_no || next.item_code,
			];
		}
		if (this.mode === "sort") {
			if (!this.sort) return [__("Finish a pick first, then choose it as Picked Wave.")];
			const next = this.sort.boxes
				.filter((b) => !b.shipped)
				.flatMap((b) => b.rows)
				.find((r) => r.in < r.qty);
			if (!next) return [__("Everything has its box: press Close Box on each.")];
			return [__("Take one from the trolley and scan it."), next.batch_no || next.item_code];
		}
		if (this.mode === "shelf")
			return [__("Press Start on a shelf, type what stands there, then press Save Shelf.")];
		if (this.mode === "pack") {
			if (!this.pack) return [__("Choose the Delivery Note of a pick you finished.")];
			const next = this.pack.rows.find((r) => r.packed + r.in_package < r.qty);
			if (!next) return [__("Everything is in: press Close Package.")];
			return [__("Put it in the box and scan it."), next.item_code];
		}
		if (this.mode === "count") {
			if (!this.count) return [__("Press Start on a level to count it.")];
			const next = this.count.rows.find((r) => !r.counted);
			if (!next) return [__("Everything is counted: press Send for Approval.")];
			if (!this.at || this.at.warehouse !== next.warehouse)
				return [__("Go to this level and scan it."), next.tote || next.warehouse];
			return [
				__("Type how many you count in Qty, then scan the item."),
				next.batch_no || next.item_code,
			];
		}
		if (this.mode === "tasks") return [__("Press Start on the first task.")];
		if (this.mode === "tools")
			return [__("Practise the other tasks: the demo has no equipment to lend.")];
		if (this.mode === "production")
			return [__("Practise the other tasks: the demo has no Work Orders.")];
		if (["returns", "couriers", "vehicle"].includes(this.mode))
			return [__("Practise the other tasks: the demo has nothing for this one.")];
		if (this.mode === "history")
			return [__("Scan an item to see where it has been."), p.history_item];
		if (this.mode === "see") return [__("Scan a rack label to see it on the map."), p.level];
		return [__("Scan the place where something is wrong."), p.level];
	}

	render_practice(esc) {
		const $box = this.$body.find(".wms-practice").empty().toggleClass("on", !!this.practice);
		if (!this.practice) {
			if (!this.on || !this.on.practice) return;
			$(`<button class="btn btn-xs btn-default">${__("Practise on demo stock")}</button>`)
				.on("click", () => this.start_practice())
				.appendTo($box);
			return;
		}
		const [text, code, button] = this.next_step();
		$box.html(`<div class="wms-qr"></div><div>
			<b>${__("PRACTICE")}</b> · ${__("demo stock only, nothing real changes")}
			<div class="wms-step">${text}</div>
			${code ? `<code>${esc(code)}</code>` : ""}
			${
				code || button
					? `<button class="btn btn-sm btn-primary">${
							button || __("Scan it for me")
					  }</button>`
					: ""
			}
			<button class="btn btn-sm btn-default" data-stop>${__("Stop Practising")}</button></div>`);
		$box.find("[data-stop]").on("click", () => this.stop_practice());
		$box.find(".btn-primary").on("click", () =>
			code ? this.scan(code) : this.practice_pick()
		);
		if (code) this.show_qr($box.find(".wms-qr"), code);
	}

	async show_qr($at, code) {
		if (!this.qr[code]) {
			const r = await frappe.call({ method: PRACTICE_API + "get_qr", args: { code } });
			this.qr[code] = r.message;
		}
		$at.html(this.qr[code]);
	}

	async practice_pick() {
		const r = await frappe.call({ method: PRACTICE_API + "start_pick", freeze: true });
		this.pick_field.set_value(r.message);
	}

	reset() {
		this.item = null; // put-away: the scanned item waiting for its location
		this.lines = []; // put-away: lines ready to post
		this.tote = null; // move: the scanned tote
		this.at = null; // pick: the level or tote the picker is standing at
		this.pick = null; // pick: rows from the server
		this.count = null; // count: rows as a counter sees them (no expected quantities)
		this.due = null; // count: the levels to count next
		this.checks = null; // shelf: the shelves to check next
		this.shelf = null; // shelf: the open one and what belongs on it
		this.pack = null; // pack: delivery lines and the open package
		this.refill = null; // refill: the moves to do
		this.hand = null; // refill: what was taken and waits for its picking level
		this.sort = null; // sort: the boxes of a picked wave
		this.placed = null; // sort: where the last scan goes
		this.sorted_serials = new Set();
		this.todo = null; // tasks: what there is to do
		this.loans = null; // tools: what is out
		this.back = null; // tools: the one that waits for its level
		this.material = null; // production: what the Work Order still needs
		this.shipped = null; // returns: the delivery the goods left with
		this.damaged = false; // returns: what is scanned next goes to the damaged goods
		this.parcels = null; // couriers: the boxes of one delivery, or everything that waits
		this.vehicle = null; // vehicle: the scanned one
		this.history = null; // history: the story of the last scan
	}

	set_mode(mode) {
		if (this.offline && !["putaway", "move", "count"].includes(mode)) {
			this.fail(__("This task needs a network."));
			this.mode_field.set_value(this.mode);
			return;
		}
		this.mode = mode;
		this.reset();
		this.source_field.$wrapper.toggle(mode === "putaway");
		this.pick_field.$wrapper.toggle(mode === "pick");
		this.wave_field.$wrapper.toggle(mode === "sort");
		this.count_field.$wrapper.toggle(mode === "count");
		this.pack_field.$wrapper.toggle(mode === "pack");
		this.area_field.$wrapper.toggle(
			["refill", "tasks", "shelf"].includes(mode) ||
				(mode === "count" && !!(this.on && this.on.suggest))
		);
		this.work_field.$wrapper.toggle(mode === "production");
		this.page.clear_primary_action();
		if (mode === "tasks") {
			this.page.set_primary_action(__("Refresh"), () => this.load_todo());
			this.load_todo();
		} else if (mode === "tools") {
			this.load_loans();
		} else if (mode === "production") {
			this.page.set_primary_action(__("Issue"), () => this.post_material());
			this.load_material();
		} else if (mode === "returns") {
			this.page.set_primary_action(__("Book In"), () => this.post_return());
		} else if (mode === "couriers") {
			this.page.set_primary_action(__("All Waiting"), () => this.load_parcels());
			this.load_parcels();
		} else if (mode === "putaway") {
			this.page.set_primary_action(__("Post"), () => this.post_putaway());
		} else if (mode === "pick") {
			this.page.set_primary_action(__("Finish Pick"), () => this.finish_pick());
			this.load_pick();
		} else if (mode === "count") {
			this.page.set_primary_action(__("Send for Approval"), () => this.send_count());
			this.load_count();
		} else if (mode === "shelf") {
			this.page.set_primary_action(__("Save Shelf"), () => this.save_shelf());
			this.load_checks();
		} else if (mode === "refill") {
			this.page.set_primary_action(__("Refresh"), () => this.load_refill());
			this.load_refill();
		} else if (mode === "sort") {
			this.load_sort();
		} else if (mode === "pack") {
			this.page.set_primary_action(__("Close Package"), () => this.close_package());
			this.load_pack();
		}
		this.render();
	}

	focus() {
		// never clear here: the next scan may be half typed
		if (!this.code.$input.val()) this.typing = false;
		setTimeout(() => this.code.$input.trigger("focus"), 50);
	}

	// A scan works wherever the last tap left the cursor. While a message is open it is refused, never lost silently.
	catch_scan(e) {
		if (!this.$body.is(":visible") || e.ctrlKey || e.metaKey || e.altKey) return;
		if ($(e.target).is("input, textarea, select, [contenteditable]")) return;
		if ($(".modal.show").length) {
			// one key is a person closing the message; a code before Enter is a scanner
			if (e.key.length === 1) this.missed = (this.missed || 0) + 1;
			if (e.key !== "Enter") return;
			if (this.missed > 2) {
				frappe.utils.play_sound("error");
				frappe.show_alert(
					{
						message: __("Not recorded: close the message, then scan again."),
						indicator: "red",
					},
					7
				);
			}
			this.missed = 0;
		} else if (e.key.length === 1) {
			this.code.$input.trigger("focus"); // this key and the rest of the code land in the box
		}
	}

	// "Type 5, then scan" leaves the cursor in Qty: keep the 5 and treat the code as a scan.
	// ponytail: told apart by speed; raise SCAN_GAP if a slow scanner's codes end up in Qty
	qty_key(e) {
		const SCAN_GAP = 50; // ms between keys; people are slower
		const now = performance.now();
		if (e.key.length === 1) {
			if (!this.burst || now - this.burst.at > SCAN_GAP)
				this.burst = { code: "", qty: this.qty.$input.val() };
			this.burst.code += e.key;
			this.burst.at = now;
			return;
		}
		if (e.key !== "Enter" && e.key !== "Tab") return;
		const burst = this.burst;
		this.burst = null;
		if (burst && burst.code.length > 3 && now - burst.at <= SCAN_GAP) {
			e.preventDefault();
			const qty = flt(burst.qty) || 1;
			this.qty.$input.val(qty); // at once: set_value only takes effect after scan() has read it
			this.qty.set_value(qty);
			this.code.$input.trigger("focus");
			this.scan(burst.code);
		} else if (e.key === "Enter") {
			e.preventDefault();
			this.code.$input.trigger("focus");
		}
	}

	fail(message) {
		this.failed = true;
		frappe.utils.play_sound("error");
		frappe.show_alert({ message, indicator: "red" }, 5);
		this.focus();
	}

	say_expiry({ batch_no, expiry_date }) {
		if (!expiry_date || !this.on || !this.on.expiry) return;
		const gone = expiry_date < frappe.datetime.get_today();
		const on = frappe.datetime.str_to_user(expiry_date);
		frappe.show_alert(
			{
				message: gone
					? __("Batch {0} expired on {1}", [batch_no, on])
					: __("Batch {0} expires on {1}", [batch_no, on]),
				indicator: gone ? "red" : "blue",
			},
			7
		);
	}

	async scan(raw) {
		const code = (raw || "").trim();
		this.code.$input.val("");
		this.code.set_value("");
		if (!code) return;
		this.queue.push(code);
		if (this.busy) return;
		this.busy = true;
		try {
			while (this.queue.length) {
				if (flt(this.qty.get_value()) >= 1e7) {
					this.qty.set_value(1); // a code that was typed into Qty
					this.fail(
						__("Qty was a code, not a quantity. It is 1 again: check it, then scan.")
					);
					break;
				}
				this.failed = true; // until it went through
				const code = this.queue.shift();
				const r = this.practice
					? await frappe.call({ method: PRACTICE_API + "resolve", args: { code } })
					: await this.look_up(code);
				this.failed = false;
				this.say_expiry(r.message);
				await this["on_" + this.mode](r.message);
				this.render();
				if (this.failed) break;
			}
		} finally {
			this.busy = false;
			this.drop_queue();
			this.focus();
			this.render();
		}
	}

	// After a refused scan the next ones may no longer mean what they did (another place, another item)
	drop_queue() {
		const dropped = this.queue.splice(0);
		if (!dropped.length) return;
		frappe.utils.play_sound("error");
		const codes = dropped.map(frappe.utils.escape_html).join(", ");
		frappe.show_alert(
			{ message: __("Not recorded, scan again: {0}", [codes]), indicator: "red" },
			10
		);
	}

	// ── put away ───────────────────────────────────────
	async on_putaway(s) {
		if (["item", "serial", "batch"].includes(s.kind)) {
			this.item = s;
			if (s.kind === "serial") this.qty.set_value(1);
			const r = await this.call("suggest_putaway", {
				item_code: s.item_code,
				qty: this.qty.get_value() || 1,
			});
			this.item.suggestion = r.message;
			return;
		}
		if (!this.item) return this.fail(__("Scan the item first, then where it goes."));
		if (s.kind === "tote" && !s.location) return this.fail(__("This tote is not placed yet."));
		this.lines.push({
			item_code: this.item.item_code,
			item_name: this.item.item_name,
			uom: this.item.uom,
			qty: this.item.kind === "serial" ? 1 : this.qty.get_value() || 1,
			serial_no: this.item.serial_no,
			batch_no: this.item.batch_no,
			target: s.code,
			target_label: s.kind === "tote" ? "🧺 " + s.label : s.label,
		});
		this.item = null;
		this.qty.set_value(1);
		frappe.utils.play_sound("click");
	}

	async post_putaway() {
		if (!this.lines.length) return this.fail(__("Nothing scanned yet."));
		if (!this.source_field.get_value()) return this.fail(__("Pick the From Warehouse."));
		const r = await this.call("putaway", {
			source_warehouse: this.source_field.get_value(),
			lines: this.lines,
		});
		frappe.show_alert({
			message: __("Put away: {0}", [r.message.stock_entry]),
			indicator: "green",
		});
		frappe.utils.play_sound("submit");
		this.lines = [];
		this.render();
		this.focus();
	}

	// ── what is next: the shared list of tasks ─────────
	async load_todo() {
		if (this.mode !== "tasks") return;
		const r = await frappe.call({
			method: TASKS_API + "get_tasks",
			args: { warehouse: this.area() },
		});
		this.todo = r.message;
		this.render();
	}

	on_tasks() {
		this.fail(__("Press Start on a task first, then scan."));
	}

	async start_task(row) {
		await frappe.call({
			method: TASKS_API + "take",
			args: { kind: row.kind, key: row.key },
		});
		const area = this.area_field.get_value();
		if (row.kind === "Pick") return this.open_task("pick", row.key);
		if (row.kind === "Refill") return this.mode_field.set_value("refill");
		if (row.kind === "Put Away") {
			await this.source_field.set_value(row.warehouse);
			return this.mode_field.set_value("putaway");
		}
		await this.count_field.set_value(row.key);
		await this.mode_field.set_value("count");
		if (area) this.area_field.set_value(area);
	}

	give_task(row) {
		frappe.prompt(
			{
				fieldname: "user",
				fieldtype: "Link",
				options: "User",
				label: __("Give to"),
				reqd: 1,
			},
			async ({ user }) => {
				await frappe.call({
					method: TASKS_API + "take",
					args: { kind: row.kind, key: row.key, user },
				});
				this.load_todo();
			},
			row.title
		);
	}

	async drop_task(row) {
		await frappe.call({ method: TASKS_API + "drop", args: { kind: row.kind, key: row.key } });
		this.load_todo();
	}

	render_todo(esc) {
		if (!this.todo) return ["", ""];
		const { rows, can_assign } = this.todo;
		const free = rows.find((r) => r.mine || !r.by);
		const prompt = free
			? __("Next: {0}", [`<b>${__(free.kind)}</b> ${esc(free.title)}`])
			: __("Nothing is waiting");
		const list = rows
			.map(
				(r, i) => `<div class="wms-row ${
					r === free ? "next" : r.by && !r.mine ? "done" : ""
				}">
				<div><b>${__(r.kind)}</b> ${esc(r.title)}<div class="text-muted">${esc(r.text)}${
					r.by ? " · " + (r.mine ? __("yours") : esc(r.by_name)) : ""
				}</div></div>
				<div class="wms-count">
					${
						can_assign
							? `<button class="btn btn-sm btn-default" data-give="${i}">${__(
									"Give to…"
							  )}</button>`
							: ""
					}
					${
						r.mine
							? `<button class="btn btn-sm btn-default" data-put-back="${i}">${__(
									"Put Back"
							  )}</button>`
							: ""
					}
					${
						r.by && !r.mine
							? ""
							: `<button class="btn btn-sm btn-primary" data-start="${i}">${__(
									"Start"
							  )}</button>`
					}
				</div></div>`
			)
			.join("");
		return [prompt, list];
	}

	// ── tools and rental units ─────────────────────────
	async load_loans() {
		const r = await frappe.call({ method: TOOLS_API + "get_loans" });
		this.loans = r.message;
		this.render();
	}

	// three tasks know codes of their own: a delivery, a courier's number, a registration
	look_up(code) {
		if (this.mode === "returns")
			return this.shipped
				? frappe.call({
						method: RETURNS_API + "check",
						args: { code, delivery_note: this.shipped.name },
				  })
				: frappe.call({ method: RETURNS_API + "find", args: { code } });
		if (this.mode === "couriers")
			return frappe.call({ method: COURIERS_API + "find", args: { code } });
		if (this.mode === "vehicle")
			return frappe.call({ method: YARD_API + "find", args: { code } });
		return this.call("resolve", { code });
	}

	// ── returns: against the delivery the goods left with (api/returns.py) ──
	on_returns(s) {
		if (this.practice) return this.fail(this.next_step()[0]);
		if (!this.shipped) {
			this.shipped = s;
			this.at = s.level ? { code: s.level, label: s.level } : null;
			return;
		}
		if (s.kind === "location") {
			this.at = s;
			return;
		}
		if (!["item", "serial", "batch"].includes(s.kind))
			return this.fail(__("Scan what came back, or the level it goes to."));
		if (s.has_serial_no && !s.serial_no) return this.fail(__("Scan the serial no."));
		if (s.has_batch_no && !s.batch_no && !s.serial_no) return this.fail(__("Scan the batch."));
		if (s.serial_no && this.lines.some((l) => l.serial_no === s.serial_no))
			return this.fail(__("{0} is scanned already.", [s.serial_no]));
		if (!this.damaged && !this.at) return this.fail(__("Scan the level it goes to first."));
		const qty = s.serial_no ? 1 : flt(this.qty.get_value()) || 1;
		const sum = (list, key) => list.reduce((n, r) => n + r[key], 0);
		const same = (r) => r.item_code === s.item_code;
		const left = sum(this.shipped.rows.filter(same), "left");
		if (sum(this.lines.filter(same), "qty") + qty > left)
			return this.fail(__("Only {0} of {1} can still come back.", [left, s.item_code]));
		this.lines.push({
			item_code: s.item_code,
			qty,
			uom: s.uom,
			serial_no: s.serial_no,
			batch_no: s.batch_no,
			damaged: this.damaged ? 1 : 0,
			target: this.damaged ? null : this.at.code,
			target_label: this.damaged ? this.shipped.damaged_level : this.at.label,
		});
		this.qty.set_value(1);
	}

	post_return() {
		if (!this.shipped || !this.lines.length)
			return this.fail(__("Scan the delivery, then what came back."));
		frappe.prompt(
			{
				fieldname: "reason",
				fieldtype: "Select",
				label: __("Why did it come back?"),
				options: this.shipped.reasons,
				reqd: 1,
			},
			async ({ reason }) => {
				const r = await frappe.call({
					method: RETURNS_API + "post",
					args: { delivery_note: this.shipped.name, lines: this.lines, reason },
					freeze: true,
				});
				frappe.show_alert({
					message: __("Booked in: {0}", [
						frappe.utils.get_form_link("Delivery Note", r.message, true),
					]),
					indicator: "green",
				});
				this.set_mode("returns");
				this.focus();
			},
			__("Book In"),
			__("Book In")
		);
	}

	render_returns(esc) {
		const s = this.shipped;
		if (!s) return [__("Scan the delivery: its number, the courier label or a serial no"), ""];
		const button = (attr, text) =>
			`<button class="btn btn-xs btn-default" ${attr}>${text}</button>`;
		const place = this.damaged ? s.damaged_level : this.at && this.at.label;
		const prompt = `${__("{0} for {1}", [
			`<b>${esc(s.name)}</b>`,
			esc(s.customer_name || s.customer),
		])}<br>${
			place
				? __("Scan what came back: it goes to {0}", [`<b>${esc(place)}</b>`])
				: __("Scan the level the goods go to")
		} ${this.damaged ? `<b class="text-danger">${__("DAMAGED")}</b>` : ""}<br>
			${s.damaged_level ? button("data-damaged", this.damaged ? __("Good again") : __("Damaged")) : ""}
			${button("data-other", __("Another Delivery"))}`;
		const lines = this.lines.map(
			(l, i) => `<div class="wms-row"><div><b>${esc(l.item_code)}</b> × ${l.qty} ${esc(
				l.uom || ""
			)}
				<span class="text-muted">${esc(l.serial_no || l.batch_no || "")}</span>
				<div class="${l.damaged ? "text-danger" : "text-muted"}">→ ${esc(l.target_label)}</div></div>
				<button class="btn btn-xs btn-default" data-remove="${i}">✕</button></div>`
		);
		const shipped = s.rows.map(
			(r) =>
				`<div class="wms-row ${r.left ? "" : "done"}"><div>${esc(r.item_code)} ${esc(
					r.item_name || ""
				)}${
					r.parts.length
						? `<div class="text-muted">${__("a set of {0}", [
								esc(r.parts.join(", ")),
						  ])}</div>`
						: ""
				}</div><div class="wms-count">${__("{0} of {1} left", [
					r.left,
					r.qty,
				])}</div></div>`
		);
		return [
			prompt,
			lines.join("") + `<p class="text-muted">${__("Shipped")}</p>` + shipped.join(""),
		];
	}

	// ── courier parcels (api/couriers.py) ──────────────
	async load_parcels(delivery_note) {
		if (this.practice) return;
		const r = await frappe.call(
			delivery_note
				? { method: COURIERS_API + "get_boxes", args: { delivery_note } }
				: { method: COURIERS_API + "waiting" }
		);
		if (this.mode !== "couriers") return;
		this.parcels = delivery_note ? r.message : { waiting: r.message };
		this.render();
		this.focus();
	}

	async on_couriers(s) {
		if (this.practice) return this.fail(this.next_step()[0]);
		if (s.kind === "note") return this.load_parcels(s.name);
		const { message } = await frappe.call({
			method: COURIERS_API + "hand_over",
			args: { parcel: s.name },
		});
		frappe.show_alert({
			message: __("{0} went with {1}. {2} still wait.", [
				message.tracking_no,
				message.courier,
				message.left,
			]),
			indicator: "green",
		});
		await this.load_parcels();
	}

	label_box(box) {
		const { name, couriers, total } = this.parcels;
		if (!couriers.length)
			return frappe.msgprint(__("Add your couriers in the Courier list first."));
		frappe.prompt(
			[
				{
					fieldname: "courier",
					fieldtype: "Select",
					label: __("Courier"),
					options: couriers,
					default: this.courier || couriers[0],
					reqd: 1,
				},
				{
					fieldname: "tracking_no",
					fieldtype: "Data",
					label: __("Tracking No"),
					description: __(
						"Scan the courier's sticker. Empty: the next number of their list."
					),
				},
				{
					fieldname: "weight",
					fieldtype: "Float",
					label: __("Weight (kg)"),
					default: box.weight,
				},
				{
					fieldname: "cash",
					fieldtype: "Float",
					label: __("Cash on Delivery"),
					description: __("0: paid already. The whole delivery is {0}.", [total]),
				},
			],
			async (values) => {
				this.courier = values.courier;
				const r = await frappe.call({
					method: COURIERS_API + "make_parcel",
					args: { delivery_note: name, packing_slip: box.slip, ...values },
					freeze: true,
				});
				this.print_parcel(r.message);
				this.load_parcels(name);
			},
			__("Label for Box {0}", [box.no]),
			__("Print Label")
		);
	}

	print_parcel(name) {
		frappe.utils.print("Courier Parcel", name, "WMS Courier Label");
	}

	render_couriers(esc) {
		const p = this.parcels;
		if (!p) return [__("Scan a delivery"), ""];
		if (p.waiting)
			return [
				p.waiting.length
					? __(
							"{0} wait for the courier: scan each label as it goes, or scan a delivery",
							[p.waiting.length]
					  )
					: __("Nothing waits. Scan a delivery to label its boxes"),
				p.waiting
					.map(
						(w) => `<div class="wms-row"><div><b>${esc(w.tracking_no)}</b> ${esc(
							w.courier
						)}
						<div class="text-muted">${esc(w.customer_name || "")} · ${esc(w.delivery_note)}</div></div>
						<div class="wms-count">${w.box_no} / ${w.boxes}
						<button class="btn btn-xs btn-default" data-print="${esc(w.name)}">${__(
							"Print"
						)}</button></div></div>`
					)
					.join(""),
			];
		const prompt = `${__("{0} for {1}", [`<b>${esc(p.name)}</b>`, esc(p.customer || "")])}${
			p.shipped ? "" : `<br>${__("Submit the Delivery Note before the courier takes it")}`
		}`;
		return [
			prompt,
			p.boxes
				.map(
					(b, i) => `<div class="wms-row ${
						b.parcel && b.parcel.status !== "Ready" ? "done" : ""
					}"><div><b>${__("Box {0}", [b.no])}</b>
					<div class="text-muted">${
						b.parcel
							? `${esc(b.parcel.tracking_no)} · ${esc(b.parcel.courier)} · ${__(
									b.parcel.status
							  )}`
							: __("no label yet")
					}</div></div>${
						b.parcel
							? `<button class="btn btn-sm btn-default" data-print="${esc(
									b.parcel.name
							  )}">${__("Print")}</button>`
							: `<button class="btn btn-sm btn-primary" data-label="${i}">${__(
									"Make Label"
							  )}</button>`
					}</div>`
				)
				.join(""),
		];
	}

	// ── a yard of vehicles (api/yard.py) ───────────────
	async on_vehicle(s) {
		if (this.practice) return this.fail(this.next_step()[0]);
		if (s.kind === "vehicle") {
			this.vehicle = s;
			return;
		}
		if (!this.vehicle) return this.fail(__("Scan the vehicle first, then its new bay."));
		await frappe.call({
			method: YARD_API + "move",
			args: { serial_no: this.vehicle.serial_no, bay: s.code },
		});
		frappe.show_alert({
			message: __("{0} stands at {1}", [this.vehicle.serial_no, s.label]),
			indicator: "green",
		});
		this.vehicle = null;
	}

	edit_vehicle() {
		const v = this.vehicle;
		const field = (fieldname, fieldtype, label, more) => ({
			fieldname,
			fieldtype,
			label,
			default: v[fieldname],
			...more,
		});
		frappe.prompt(
			[
				field("status", "Select", __("Status"), { options: ["", ...v.statuses] }),
				field("registration_no", "Data", __("Registration")),
				field("key_place", "Data", __("Key Hangs At")),
				field("odometer", "Int", __("Odometer")),
				field("belongs_to", "Link", __("Belongs To"), { options: "Customer" }),
				field("note", "Small Text", __("Note")),
			],
			async (values) => {
				const all = [
					"status",
					"registration_no",
					"key_place",
					"odometer",
					"belongs_to",
					"note",
				];
				const r = await frappe.call({
					method: YARD_API + "set_vehicle",
					args: {
						serial_no: v.serial_no,
						// an emptied field is left out of `values`
						values: Object.fromEntries(all.map((f) => [f, values[f] || null])),
					},
				});
				this.vehicle = r.message;
				this.render();
				this.focus();
			},
			v.serial_no,
			__("Save")
		);
	}

	render_vehicle(esc) {
		const v = this.vehicle;
		if (!v) return [__("Scan a vehicle: its serial no (VIN) or registration"), ""];
		const facts = [
			[__("Status"), v.status],
			[__("Registration"), v.registration_no],
			[__("Key"), v.key_place],
			[__("Odometer"), v.odometer],
			[__("Belongs To"), v.belongs_to],
			[__("Note"), v.note],
		].filter(([, value]) => value);
		const late = v.long && v.days > v.long;
		return [
			__("{0}: scan a bay to move it there", [`<b>${esc(v.serial_no)}</b>`]),
			`<div class="wms-row"><div><b>${esc(v.item_name || v.item_code)}</b>
				<div>${esc(v.place.join(" › "))}</div>
				${facts.map(([k, x]) => `<div class="text-muted">${k}: ${esc(String(x))}</div>`).join("")}</div>
				<div class="wms-count ${late ? "text-danger" : ""}">${
				v.days === null ? "" : __("{0} days", [v.days])
			}</div></div>
			<button class="btn btn-sm btn-default" data-vehicle>${__("Change")}</button>`,
		];
	}

	async on_tools(s) {
		if (s.kind === "location" && this.back) {
			const r = await frappe.call({
				method: TOOLS_API + "take_back",
				args: { serial_no: this.back.serial_no, level: s.code },
			});
			frappe.show_alert({
				message: r.message.late
					? __("Back, {0} days late", [r.message.late])
					: __("Back in stock"),
				indicator: r.message.late ? "orange" : "green",
			});
			this.back = null;
			return this.load_loans();
		}
		if (s.kind !== "serial") return this.fail(__("Scan the serial no of the equipment."));
		this.back = (this.loans || []).find((l) => l.serial_no === s.serial_no) || null;
		if (!this.back) this.lend(s);
	}

	lend(s) {
		frappe.prompt(
			[
				{
					fieldname: "borrower_type",
					fieldtype: "Select",
					options: ["Employee", "Customer", "Supplier", "User"],
					default: "Employee",
					label: __("Borrower Type"),
					reqd: 1,
				},
				{
					fieldname: "borrower",
					fieldtype: "Dynamic Link",
					options: "borrower_type",
					label: __("Borrower"),
					reqd: 1,
				},
				{ fieldname: "days", fieldtype: "Int", label: __("Days") },
			],
			async (values) => {
				await frappe.call({
					method: TOOLS_API + "lend",
					args: { serial_no: s.serial_no, ...values },
				});
				frappe.utils.play_sound("submit");
				this.load_loans();
			},
			__("Lend {0}", [s.serial_no])
		);
	}

	render_tools(esc) {
		const prompt = this.back
			? __("{0} comes back: scan the level you put it on", [
					`<b>${esc(this.back.serial_no)}</b>`,
			  ])
			: __("Scan the serial no: to lend it, or to take it back");
		const list = (this.loans || [])
			.map(
				(l) => `<div class="wms-row"><div><b>${esc(l.serial_no)}</b> ${esc(
					l.item_name || ""
				)}<div class="text-muted">${esc(l.borrower)}</div></div>
				<div class="wms-count ${l.overdue ? "text-danger" : ""}">${
					l.overdue
						? __("{0} days late", [l.overdue])
						: frappe.datetime.str_to_user(l.due_on)
				}</div></div>`
			)
			.join("");
		return [prompt, list];
	}

	// ── issue to production ────────────────────────────
	async load_material() {
		if (this.mode !== "production") return;
		const name = this.work_field.get_value();
		this.material = null;
		this.lines = [];
		this.at = null;
		if (!(await this.may_open("Work Order", name))) return;
		if (name) {
			const r = await frappe.call({
				method: PRODUCTION_API + "get_material",
				args: { work_order: name },
			});
			this.material = r.message;
		}
		this.render();
		this.focus();
	}

	scanned(item_code) {
		return this.lines
			.filter((l) => l.item_code === item_code)
			.reduce((sum, l) => sum + l.qty, 0);
	}

	on_production(s) {
		if (!this.material) return this.fail(__("Choose the Work Order first."));
		if (s.kind === "location" || s.kind === "tote") {
			this.at = s;
			return;
		}
		const warehouse = s.kind === "serial" ? s.warehouse : this.at && this.at.warehouse;
		if (!warehouse) return this.fail(__("Scan where you take it from first."));
		const row = this.material.rows.find((r) => r.item_code === s.item_code);
		if (!row) return this.fail(__("{0} is not needed for this Work Order.", [s.item_code]));
		if (s.serial_no && this.lines.some((l) => l.serial_no === s.serial_no))
			return this.fail(__("Already scanned."));
		const qty = s.kind === "serial" ? 1 : this.qty.get_value() || 1;
		if (this.scanned(s.item_code) + qty > row.left + 0.001)
			return this.fail(
				__("Only {0} more is needed.", [row.left - this.scanned(s.item_code)])
			);
		this.lines.push({
			item_code: s.item_code,
			qty,
			warehouse,
			serial_no: s.serial_no,
			batch_no: s.batch_no,
		});
		this.qty.set_value(1);
		frappe.utils.play_sound("click");
	}

	async post_material() {
		if (!this.material || !this.lines.length) return this.fail(__("Nothing scanned yet."));
		const r = await frappe.call({
			method: PRODUCTION_API + "issue",
			args: { work_order: this.material.name, lines: this.lines },
			freeze: true,
		});
		frappe.show_alert({ message: __("Issued: {0}", [r.message]), indicator: "green" });
		frappe.utils.play_sound("submit");
		await this.load_material();
	}

	render_production(esc) {
		if (!this.material) return [__("Choose a Work Order"), ""];
		const left = (r) => r.left - this.scanned(r.item_code);
		const next = this.material.rows.find((r) => left(r) > 0);
		const prompt = !next
			? __("Everything is there: press Issue")
			: this.at
			? __("At {0}: scan the material", [`<b>${esc(this.at.label)}</b>`])
			: __("Scan the level you take from, then the material");
		const list = this.material.rows
			.map(
				(r) => `<div class="wms-row ${left(r) <= 0 ? "done" : r === next ? "next" : ""}">
				<div><b>${esc(r.item_code)}</b> ${esc(r.item_name || "")}</div>
				<div class="wms-count">${r.needed - left(r)} / ${r.needed} ${esc(r.uom || "")}</div></div>`
			)
			.join("");
		return [prompt, list];
	}

	// ── move tote ──────────────────────────────────────
	async on_move(s) {
		if (s.kind === "tote") {
			this.tote = s;
			return;
		}
		if (s.kind !== "location") return this.fail(__("Scan a tote, then its new location."));
		if (!this.tote) return this.fail(__("Scan the tote first."));
		const r = await this.call("move_tote", { storage_bin: this.tote.code, location: s.code });
		frappe.show_alert({
			message: __("{0} moved to {1}", [this.tote.code, r.message.to]),
			indicator: "green",
		});
		frappe.utils.play_sound("submit");
		this.tote = null;
	}

	// ── refill ─────────────────────────────────────────
	async load_refill() {
		if (this.mode !== "refill") return;
		const r = await frappe.call({
			method: REFILL_API + "get_refills",
			args: { warehouse: this.area() },
		});
		this.refill = r.message;
		this.render();
		this.focus();
	}

	async on_refill(s) {
		if (!this.refill) return;
		const moves = this.refill.moves;
		if (s.kind === "location" || s.kind === "tote") {
			if (this.hand) return this.post_refill(s);
			const move = moves.find((m) => m.source === s.warehouse);
			if (!move) return this.fail(__("Nothing to take from {0}.", [s.label]));
			this.at = s;
			this.qty.set_value(move.has_serial_no ? 1 : move.qty);
			return;
		}
		const source = s.kind === "serial" ? s.warehouse : this.at && this.at.warehouse;
		if (!source) return this.fail(__("Scan where you take it from first."));
		const hand = this.hand;
		if (hand && (hand.move.item_code !== s.item_code || hand.move.source !== source))
			return this.fail(__("Put {0} on its level first.", [hand.move.item_code]));
		const here = moves.filter((m) => m.item_code === s.item_code && m.source === source);
		const move = here.find((m) => m.batch_no === s.batch_no) || here[0];
		if (!move) return this.fail(__("{0} is not on the list for this place.", [s.code]));
		if (move.has_serial_no && s.kind !== "serial")
			return this.fail(__("Scan each serial no."));
		if (s.kind === "batch" && move.batch_no !== s.batch_no)
			return this.fail(__("Take batch {0}: it expires first.", [move.batch_no]));
		if (s.kind === "serial") {
			const serials = hand ? hand.serials : [];
			if (serials.includes(s.serial_no)) return this.fail(__("Already scanned."));
			this.hand = { move, serials: [...serials, s.serial_no] };
			this.hand.qty = this.hand.serials.length;
		} else {
			this.hand = { move, serials: [], qty: this.qty.get_value() || move.qty };
		}
		frappe.utils.play_sound("click");
	}

	async post_refill(s) {
		const { move, qty, serials } = this.hand;
		await frappe.call({
			method: REFILL_API + "refill",
			args: {
				item_code: move.item_code,
				source: move.source,
				target: s.code,
				qty,
				serial_no: serials.join("\n"),
				batch_no: move.batch_no,
			},
		});
		frappe.show_alert({
			message: __("{0} × {1} moved to {2}", [move.item_code, qty, s.label]),
			indicator: "green",
		});
		frappe.utils.play_sound("submit");
		this.hand = null;
		this.at = null;
		this.qty.set_value(1);
		await this.load_refill();
	}

	render_refill(esc) {
		if (!this.refill) return ["", ""];
		const { moves, short } = this.refill;
		const place = (path) => esc(path.join(" › "));
		const hand = this.hand;
		const next = hand
			? hand.move
			: moves.find((m) => this.at && m.source === this.at.warehouse) || moves[0];
		let prompt = __("Every picking level is above its minimum");
		if (hand) {
			prompt = __("Take {0} to {1} and scan it", [
				`<b>${esc(hand.move.item_code)} × ${hand.qty}</b>`,
				`<b>${esc(hand.move.target)}</b>`,
			]);
			prompt += ` <button class="btn btn-xs btn-default" data-drop>${__("Cancel")}</button>`;
		} else if (this.at) {
			prompt = __("At {0}: scan {1}", [
				`<b>${esc(this.at.label)}</b>`,
				`<b>${esc(next.batch_no || next.item_code)}</b>`,
			]);
		} else if (next) {
			prompt = __("Go to {0} and scan it", [`<b>${esc(next.source_label)}</b>`]);
		} else if (short.length) {
			prompt = __("Nothing can be refilled now");
		}
		const list = moves
			.map(
				(m) => `<div class="wms-row ${m === next ? "next" : ""}">
					<div><b>${esc(m.item_code)}</b> ${esc(m.item_name || "")}${
					m.batch_no ? " · " + esc(m.batch_no) : ""
				}
					<div class="text-muted">${__("From")}: ${place(m.source_place)}${
					m.tote ? " · 🧺 " + esc(m.tote) : ""
				}</div>
					<div class="text-muted">${__("To")}: ${place(m.target_place)} (${__("has {0} of {1}", [
					m.have,
					m.max,
				])})</div></div>
					<div class="wms-count">${m.qty} ${esc(m.uom || "")}</div>
				</div>`
			)
			.join("");
		const missing = short
			.map(
				(m) => `<div class="wms-row">
					<div><b>${esc(m.item_code)}</b> ${esc(m.item_name || "")}
					<div class="text-muted">${esc(m.target)}: ${__(
					"not enough free stock to refill it from"
				)}</div></div>
					<div class="wms-count text-danger">${__("{0} short", [m.missing])}</div>
				</div>`
			)
			.join("");
		return [prompt, list + missing];
	}

	// ── pick ───────────────────────────────────────────
	async load_pick() {
		const name = this.pick_field.get_value();
		this.pick = null;
		if (!(await this.may_open("Pick List", name))) return;
		if (name) {
			const r = await frappe.call({
				method: WMS_API + "get_pick",
				args: { pick_list: name },
			});
			this.pick = r.message;
		}
		this.render();
		this.focus();
	}

	async on_pick(s) {
		if (!this.pick) return this.fail(__("Choose the Pick List first."));
		if (s.kind === "location" || s.kind === "tote") {
			this.at = s;
			return;
		}
		await frappe.call({
			method: WMS_API + "record_pick",
			args: {
				pick_list: this.pick.name,
				code: s.code,
				qty: this.qty.get_value() || 1,
				warehouse: this.at ? this.at.warehouse : null,
			},
		});
		frappe.utils.play_sound("click");
		this.qty.set_value(1);
		const r = await frappe.call({
			method: WMS_API + "get_pick",
			args: { pick_list: this.pick.name },
		});
		this.pick = r.message;
	}

	finish_pick() {
		if (!this.pick) return this.fail(__("Choose the Pick List first."));
		const short = this.pick.rows.filter((r) => r.picked < r.qty);
		const msg = short.length
			? this.pick.emails_customer
				? __("{0} line(s) are short. Ship what was picked and email the customer?", [
						short.length,
				  ])
				: __("{0} line(s) are short. Ship what was picked?", [short.length])
			: __("Everything is picked. Submit the pick?");
		const dialog = frappe.confirm(msg, async () => {
			const r = await frappe.call({
				method: WMS_API + "finish_pick",
				args: { pick_list: this.pick.name },
				freeze: true,
			});
			const res = r.message;
			const notes = (res.delivery_notes || [])
				.map((dn) => `<a href="/app/delivery-note/${encodeURIComponent(dn)}">${dn}</a>`)
				.join(", ");
			frappe.msgprint({
				title: __("Pick submitted"),
				indicator: "green",
				message: [
					__("Pick List {0} is submitted.", [res.pick_list]),
					res.sort
						? `<b>${__("Next: sort the goods into a box per delivery.")}</b>`
						: "",
					res.short.length
						? __("{0} line(s) were short.", [res.short.length])
						: __("Nothing was short."),
					res.notified.length
						? __("Emailed: {0}", [res.notified.map((n) => n.email).join(", ")])
						: "",
					notes ? __("Delivery Note to pack and submit: {0}", [notes]) : "",
				]
					.filter(Boolean)
					.join("<br>"),
			});
			this.pick_field.set_value("");
			if (res.sort) this.open_task("sort", res.pick_list);
		});
		// Desk answers Yes on Enter, and every scan ends with Enter: a stray scan must not ship the pick
		dialog.confirm_dialog = false;
	}

	// ── sort a wave ────────────────────────────────────
	async load_sort() {
		if (this.mode !== "sort") return;
		const name = this.wave_field.get_value();
		if (!this.sort || this.sort.name !== name) this.sorted_serials.clear();
		this.sort = null;
		this.placed = null;
		if (!(await this.may_open("Pick List", name))) return;
		if (name) {
			const r = await frappe.call({
				method: WAVE_API + "get_sort",
				args: { pick_list: name },
			});
			this.sort = r.message;
		}
		this.render();
		this.focus();
	}

	async on_sort(s) {
		if (!this.sort) return this.fail(__("Choose the picked wave first."));
		if (s.kind === "serial" && this.sorted_serials.has(s.serial_no))
			return this.fail(__("Serial No {0} is already sorted.", [s.serial_no]));
		const pick_list = this.sort.name;
		const r = await frappe.call({
			method: WAVE_API + "sort_scan",
			args: { pick_list, code: s.code, qty: this.qty.get_value() || 1 },
		});
		if (s.kind === "serial") this.sorted_serials.add(s.serial_no);
		frappe.utils.play_sound(r.message.over ? "error" : "click");
		this.qty.set_value(1);
		const next = await frappe.call({ method: WAVE_API + "get_sort", args: { pick_list } });
		this.sort = next.message;
		this.placed = r.message;
	}

	async close_box(delivery_note) {
		const r = await frappe.call({
			method: WMS_API + "close_package",
			args: { delivery_note },
			freeze: true,
		});
		frappe.show_alert({
			message: __("Packing Slip {0}", [r.message.packing_slip]),
			indicator: "green",
		});
		frappe.utils.play_sound("submit");
		await this.load_sort();
	}

	render_sort(esc) {
		if (!this.sort) return [__("Choose the picked wave to sort"), ""];
		const boxes = this.sort.boxes;
		const left = (b) => (b.shipped ? [] : b.rows.filter((r) => r.in < r.qty));
		let prompt = boxes.some((b) => left(b).length)
			? __("Scan what is in your hand; Qty is how many you hold")
			: boxes.some((b) => b.open)
			? __("Everything is sorted: close the boxes")
			: __("Everything is packed: submit the Delivery Notes to ship");
		if (this.placed) {
			const put = this.placed.placed.map(
				(p) => `<div class="wms-put">${__("Put {0} in box {1}", [
					p.qty,
					`<b>${p.box}</b>`,
				])}
					<span class="text-muted">${esc(p.customer || "")}</span></div>`
			);
			if (this.placed.over)
				put.push(
					`<div class="wms-put text-danger">${__("{0} left over: put back in stock", [
						this.placed.over,
					])}</div>`
				);
			prompt = `<b>${esc(this.placed.item_code)}</b>${put.join("")}<div>${prompt}</div>`;
		}
		const hit = new Set((this.placed ? this.placed.placed : []).map((p) => p.box));
		const list = boxes
			.map((b) => {
				const todo = left(b);
				return `<div class="wms-row ${
					hit.has(b.box) ? "next" : todo.length || b.open ? "" : "done"
				}">
					<div class="wms-box">${b.box}</div>
					<div style="flex:1"><b>${esc(b.customer || "")}</b>
					<span class="text-muted">${esc(b.orders.join(", ") || b.delivery_note)}</span>
					${todo
						.map(
							(r) =>
								`<div>${esc(r.item_code)}${
									r.batch_no ? " · " + esc(r.batch_no) : ""
								}
								<span class="text-muted">${r.in} / ${r.qty} ${esc(r.uom || "")}</span></div>`
						)
						.join("")}
					${
						todo.length
							? ""
							: `<div class="text-muted">${
									b.shipped ? __("Shipped") : __("Complete")
							  } ·
								${frappe.utils.get_form_link("Delivery Note", b.delivery_note, true)}</div>`
					}</div>
					${
						b.open
							? `<button class="btn btn-sm btn-default" data-close="${esc(
									b.delivery_note
							  )}">${__("Close Box")}</button>`
							: ""
					}
				</div>`;
			})
			.join("");
		return [prompt, list];
	}

	// ── pack ───────────────────────────────────────────
	async load_pack() {
		const name = this.pack_field.get_value();
		this.pack = null;
		if (!(await this.may_open("Delivery Note", name))) return;
		if (name) {
			const r = await frappe.call({
				method: WMS_API + "get_pack",
				args: { delivery_note: name },
			});
			this.pack = r.message;
		}
		this.render();
		this.focus();
	}

	async on_pack(s) {
		if (!this.pack) return this.fail(__("Choose the Delivery Note first."));
		await frappe.call({
			method: WMS_API + "pack_scan",
			args: { delivery_note: this.pack.name, code: s.code, qty: this.qty.get_value() || 1 },
		});
		frappe.utils.play_sound("click");
		this.qty.set_value(1);
		const r = await frappe.call({
			method: WMS_API + "get_pack",
			args: { delivery_note: this.pack.name },
		});
		this.pack = r.message;
	}

	async close_package() {
		if (!this.pack) return this.fail(__("Choose the Delivery Note first."));
		const r = await frappe.call({
			method: WMS_API + "close_package",
			args: { delivery_note: this.pack.name },
			freeze: true,
		});
		frappe.show_alert({
			message: __("Package {0} closed ({1})", [r.message.package, r.message.packing_slip]),
			indicator: "green",
		});
		frappe.utils.play_sound("submit");
		await this.load_pack();
	}

	// ── count ──────────────────────────────────────────
	async load_count() {
		if (this.mode !== "count") return;
		if (this.offline) {
			this.count = this.offline.count;
			return this.render();
		}
		const name = this.count_field.get_value();
		this.count = null;
		this.due = null;
		this.at = null;
		if (!(await this.may_open("Cycle Count", name))) return;
		if (name) {
			const r = await frappe.call({
				method: WMS_API + "get_count",
				args: { cycle_count: name },
			});
			this.count = r.message;
		} else if (this.on && this.on.suggest) {
			const r = await frappe.call({
				method: COUNTS_API + "suggest_counts",
				args: { warehouse: this.area() },
			});
			if (this.mode !== "count") return;
			this.due = r.message;
		}
		this.render();
		this.focus();
	}

	async start_count(location) {
		const r = await frappe.call({
			method: COUNTS_API + "start_count",
			args: { location },
			freeze: true,
		});
		this.count_field.set_value(r.message); // loads it
	}

	send_count() {
		if (this.offline || this.jobs().length)
			return this.fail(__("Send what is waiting on this device first."));
		if (!this.count) return this.fail(__("Choose the Cycle Count first."));
		const name = this.count.name;
		const left = this.count.rows.filter((r) => !r.counted).length;
		const run = (method) =>
			frappe.xcall("run_doc_method", { dt: "Cycle Count", dn: name, method });
		const send = async () => {
			if (left) await run("mark_uncounted_as_zero");
			await run("send_for_approval");
			frappe.show_alert({
				message: __("{0} waits for approval", [name]),
				indicator: "green",
			});
			frappe.utils.play_sound("submit");
			this.count_field.set_value("");
		};
		const dialog = frappe.confirm(
			left
				? __("{0} line(s) were not counted. Record them as zero and send the count?", [
						left,
				  ])
				: __("Send the count for approval?"),
			send
		);
		dialog.confirm_dialog = false; // a stray scan ends with Enter and must not answer Yes
	}

	// ── check a shop shelf (api/shop.py) ────────────────
	async load_checks() {
		if (this.mode !== "shelf") return;
		this.shelf = null;
		const r = await frappe.call({
			method: SHOP_API + "suggest_checks",
			args: { warehouse: this.area() },
		});
		if (this.mode !== "shelf") return;
		this.checks = r.message;
		this.render();
		this.focus();
	}

	async open_shelf(warehouse) {
		const r = await frappe.call({ method: SHOP_API + "get_shelf", args: { warehouse } });
		this.shelf = { warehouse, rows: r.message };
		this.render();
		this.focus();
	}

	async on_shelf(s) {
		if (s.kind === "location") {
			if (this.shelf && this.shelf.rows.some((r) => r.qty != null))
				return this.fail(__("Save this shelf first."));
			return this.open_shelf(s.warehouse);
		}
		if (!this.shelf) return this.fail(__("Scan the shelf first."));
		const row = this.shelf.rows.find((r) => r.item_code === s.item_code);
		if (!row)
			return this.fail(__("{0} does not belong on this shelf.", [s.item_code || s.code]));
		row.qty = (row.qty || 0) + (this.qty.get_value() || 1);
		this.qty.set_value(1);
		frappe.utils.play_sound("click");
	}

	save_shelf() {
		if (!this.shelf) return this.fail(__("Scan the shelf first."));
		const { warehouse, rows } = this.shelf;
		const left = rows.filter((r) => r.qty == null).length;
		const save = async () => {
			const r = await frappe.call({
				method: SHOP_API + "check_shelf",
				args: {
					warehouse,
					counts: Object.fromEntries(rows.map((r) => [r.item_code, r.qty || 0])),
				},
				freeze: true,
			});
			frappe.utils.play_sound("submit");
			frappe.show_alert({ message: __("{0} is checked", [warehouse]), indicator: "green" });
			const extra = r.message.too_many;
			if (extra.length)
				frappe.msgprint({
					title: __("More than the books say"),
					indicator: "orange",
					message:
						__(
							"The shelves hold more of these than ERPNext has here. Count the stock:"
						) +
						"<br>" +
						extra
							.map((x) =>
								__("{0}: {1} on the shelves, {2} in ERPNext", [
									`<b>${frappe.utils.escape_html(x.item_code)}</b>`,
									x.shelves,
									x.book,
								])
							)
							.join("<br>"),
				});
			if (r.message.short.length) this.ask_reasons(r.message);
			await this.load_checks();
		};
		if (!left) return save();
		const dialog = frappe.confirm(
			__("{0} item(s) were not counted. Save them as zero?", [left]),
			save
		);
		dialog.confirm_dialog = false; // a stray scan ends with Enter and must not answer Yes
	}

	// what is missing after a check: it is kept already, the reason can wait or be left out
	ask_reasons({ short, reasons }) {
		const dialog = new frappe.ui.Dialog({
			title: __("Fewer than expected"),
			fields: short.map((s) => ({
				fieldname: s.name,
				fieldtype: "Select",
				label: __("{0}: {1} missing. Why?", [
					frappe.utils.escape_html(s.item_name),
					s.missing,
				]),
				options: reasons,
				default: reasons[0],
			})),
			primary_action_label: __("Save"),
			primary_action: async (values) => {
				for (const s of short)
					if (values[s.name] && values[s.name] !== reasons[0])
						await frappe.xcall("warehouse_management.api.losses.set_reason", {
							name: s.name,
							reason: values[s.name],
						});
				dialog.hide();
				this.focus();
			},
		});
		dialog.show();
	}

	render_shelf(esc) {
		if (this.shelf)
			return [
				__("At {0}: type how many there are, or scan each item", [
					`<b>${esc(this.shelf.warehouse)}</b>`,
				]),
				this.shelf.rows
					.map(
						(r, i) => `<div class="wms-row ${r.qty == null ? "" : "done"}">
					<div><b>${esc(r.item_name || r.item_code)}</b>
					<div class="text-muted">${esc(r.item_code)}</div></div>
					<input class="form-control wms-shelf-qty" data-shelf-qty="${i}" type="number" min="0" inputmode="decimal"
						value="${r.qty == null ? "" : r.qty}" aria-label="${esc(__("Qty of {0}", [r.item_code]))}">
				</div>`
					)
					.join(""),
			];
		if (!this.checks) return [__("Scan a shelf"), ""];
		return [
			this.checks.length
				? __("Scan a shelf, or start with one of these")
				: __("No shelf has a plan yet: make Refill Rules for it"),
			this.checks
				.map(
					(c) => `<div class="wms-row"><div><b>${esc(c.place)}</b>
					<div class="text-muted">${
						c.checked ? __("Last checked {0}", [esc(c.checked)]) : __("Never checked")
					}${c.why ? ` · <b class="text-danger">${esc(c.why)}</b>` : ""}</div></div>
					<button class="btn btn-sm btn-default" data-shelf="${esc(c.warehouse)}"
						aria-label="${esc(__("Check {0}", [c.place]))}">${__("Start")}</button></div>`
				)
				.join(""),
		];
	}

	// ── show on the map ────────────────────────────────
	async on_see(s) {
		const r = await frappe.call({ method: WMS_API + "see", args: { code: s.code } });
		frappe.route_options = r.message;
		frappe.set_route("warehouse-3d");
	}

	// ── report a problem ───────────────────────────────
	on_problem(s) {
		const place = ["location", "tote"].includes(s.kind) && s.location;
		if (!place) return this.fail(__("Scan the rack label, or a tote that stands there."));
		this.report_problem(place);
	}

	report_problem(location) {
		frappe.require("/assets/warehouse_management/js/wm_desk.js", () =>
			window.wm.report_problem({ location })
		);
	}

	async on_count(s) {
		if (!this.count) return this.fail(__("Choose the Cycle Count first."));
		if (s.kind === "location" || s.kind === "tote") {
			this.at = s;
			return;
		}
		if (!this.at) return this.fail(__("Scan the location or tote first."));
		await this.call("record_count", {
			cycle_count: this.count.name,
			code: s.code,
			warehouse: this.at.warehouse,
			qty: this.qty.get_value() || 1,
		});
		frappe.utils.play_sound("click");
		this.qty.set_value(1);
		const r = await this.call("get_count", { cycle_count: this.count.name });
		this.count = r.message;
	}

	// ── where did it go? ───────────────────────────────
	async on_history(s, limit) {
		if (!["item", "serial", "batch"].includes(s.kind))
			return this.fail(__("Scan an item, serial no or batch to see its history."));
		const r = await frappe.call({
			method: HISTORY_API + "get_history",
			args: { code: s.code, limit },
		});
		this.history = r.message;
	}

	render_history(esc) {
		const h = this.history;
		if (!h) return [__("Scan an item, serial no or batch to see where it has been"), ""];
		const place = (p) =>
			p.hidden
				? `<i>${__("a place you cannot see")}</i>`
				: [
						p.tote ? "🧺 " + esc(p.tote) : "",
						[...p.path, p.label].filter(Boolean).map(esc).join(" › "),
				  ]
						.filter(Boolean)
						.join(" · ");
		const amount = (qty) => (h.kind === "serial" || !qty ? "" : `${qty} ${esc(h.uom || "")}`);
		const now = h.now.length
			? h.now
					.slice(0, 5)
					.map((n) => `<div class="wms-put">${amount(n.qty)} ${place(n)}</div>`)
					.join("") +
			  (h.now.length > 5
					? `<div>${__("and {0} more places", [h.now.length - 5])}</div>`
					: "")
			: `<div class="wms-put">${__("Not in stock now")}</div>`;
		const title = h.kind === "item" ? h.item_code : `${h.code} · ${h.item_code}`;
		const prompt = `<b>${esc(title)}</b> ${esc(h.item_name || "")}${now}`;
		const list = h.events
			.map((e) => {
				const where = [e.from, e.to].filter(Boolean).map(place).join(" → ");
				const about = [
					frappe.datetime.str_to_user(e.at),
					e.who && esc(e.who),
					e.name && frappe.utils.get_form_link(e.doctype, e.name, true),
				].filter(Boolean);
				return `<div class="wms-row">
					<div><b>${esc(e.what)}</b>${e.party ? " · " + esc(e.party) : ""}
					<div>${where}</div>
					<div class="text-muted">${about.join(" · ")}</div></div>
					<div class="wms-count">${amount(e.qty)}</div>
				</div>`;
			})
			.join("");
		const more = !h.more
			? ""
			: h.last_page
			? `<div class="text-muted">${__(
					"Older records are in ERPNext's Stock Ledger report."
			  )}</div>`
			: `<button class="btn btn-default btn-sm" data-older>${__("Show older")}</button>`;
		return [prompt, (list || `<div class="text-muted">${__("No records yet.")}</div>`) + more];
	}

	render_due(esc) {
		if (!this.due) return [__("Choose a Cycle Count"), ""];
		const { rows, total } = this.due;
		if (!rows.length) return [__("Nothing is due for counting"), ""];
		const list = rows
			.map(
				(d) => `<div class="wms-row">
					<div><b>${esc(d.label)}</b>
					<div class="text-muted">${esc(d.path.join(" › "))}</div>
					<div class="text-muted">${esc(d.reason)}</div></div>
					<button class="btn btn-sm btn-default" data-count="${esc(d.location)}"
						aria-label="${esc(__("Start counting {0}", [d.label]))}">${__("Start")}</button>
				</div>`
			)
			.join("");
		return [
			__("Count these first ({0} of {1} due), or choose a Cycle Count", [
				rows.length,
				total,
			]),
			list,
		];
	}

	// ── view ───────────────────────────────────────────
	render() {
		const esc = frappe.utils.escape_html;
		let prompt = "";
		let list = "";
		if (this.mode === "tasks") {
			[prompt, list] = this.render_todo(esc);
		} else if (this.mode === "tools") {
			[prompt, list] = this.render_tools(esc);
		} else if (this.mode === "production") {
			[prompt, list] = this.render_production(esc);
		} else if (["returns", "couriers", "vehicle", "shelf"].includes(this.mode)) {
			[prompt, list] = this["render_" + this.mode](esc);
		} else if (this.mode === "putaway") {
			prompt = this.item
				? __("{0}: scan where it goes", [`<b>${esc(this.item.item_code)}</b>`]) +
				  (this.item.suggestion
						? ` — ${__("suggested")} <b>${esc(this.item.suggestion.label)}</b> (${esc(
								this.item.suggestion.reason
						  )})`
						: "")
				: __("Scan an item, serial no or batch");
			list = this.lines
				.map(
					(l, i) => `<div class="wms-row">
						<div><b>${esc(l.item_code)}</b> × ${l.qty} ${esc(l.uom || "")}
						${l.serial_no ? `<span class="text-muted">${esc(l.serial_no)}</span>` : ""}
						<div class="text-muted">→ ${esc(l.target_label)}</div></div>
						<button class="btn btn-xs btn-default" data-remove="${i}">✕</button>
					</div>`
				)
				.join("");
		} else if (this.mode === "move") {
			prompt = this.tote
				? __("Tote {0} (now at {1}): scan its new location", [
						`<b>${esc(this.tote.code)}</b>`,
						esc(this.tote.location || __("nowhere")),
				  ])
				: __("Scan a tote");
		} else if (this.mode === "refill") {
			[prompt, list] = this.render_refill(esc);
		} else if (this.mode === "sort") {
			[prompt, list] = this.render_sort(esc);
		} else if (this.mode === "history") {
			[prompt, list] = this.render_history(esc);
		} else if (this.mode === "see") {
			prompt = __("Scan a rack label, a tote or a serial no to open the map there");
		} else if (this.mode === "problem") {
			prompt = __("Scan the rack label where something is wrong");
		} else if (this.mode === "pack") {
			if (!this.pack) {
				prompt = __("Choose the Delivery Note to pack");
			} else {
				const left = this.pack.rows.some((r) => r.packed + r.in_package < r.qty);
				prompt = this.pack.package
					? __("Package {0} is open: scan items into it, then Close Package", [
							`<b>${this.pack.package}</b>`,
					  ])
					: left
					? __("Scan an item to start the next package")
					: __("Everything is packed: submit the Delivery Note to ship");
				list = this.pack.rows
					.map((r) => {
						const done = r.packed + r.in_package >= r.qty;
						return `<div class="wms-row ${done ? "done" : ""}">
						<div><b>${esc(r.item_code)}</b> ${esc(r.item_name || "")}
						${
							r.in_package
								? `<div class="text-muted">${__("in this package")}: ${
										r.in_package
								  }</div>`
								: ""
						}</div>
						<div class="wms-count">${r.packed + r.in_package} / ${r.qty} ${esc(r.uom || "")}</div>
					</div>`;
					})
					.join("");
			}
		} else if (this.mode === "count") {
			if (!this.count) {
				[prompt, list] = this.render_due(esc);
			} else {
				const places = new Set(this.count.rows.map((r) => r.warehouse));
				prompt = this.at
					? __("At {0}: scan what is there", [`<b>${esc(this.at.label)}</b>`])
					: places.size === 1
					? __("Go to {0}, scan it, then everything on it", [
							`<b>${esc([...places][0])}</b>`,
					  ])
					: __("Scan a location or tote, then everything on it");
				list = this.count.rows
					.map(
						(r) => `<div class="wms-row ${r.counted ? "done" : ""}">
						<div><b>${esc(r.item_code)}</b>${r.batch_no ? " · " + esc(r.batch_no) : ""}
						<div class="text-muted">${esc(r.warehouse)}</div></div>
						<div class="wms-count">${r.counted ? r.counted_qty : "—"}</div>
					</div>`
					)
					.join("");
			}
		} else if (this.pick) {
			const next = this.pick.rows.find((r) => r.picked < r.qty);
			prompt = this.at
				? __("At {0}: scan the items", [`<b>${esc(this.at.label)}</b>`])
				: next
				? __("Go to {0}, scan it, then the items", [
						`<b>${esc(next.tote || next.level || next.warehouse)}</b>`,
				  ])
				: __("All picked: Finish Pick");
			list = this.pick.rows
				.map((r) => {
					const where = [r.floor_name, ...(r.zone_path || []), r.slot_label]
						.filter(Boolean)
						.join(" › ");
					const done = r.picked >= r.qty;
					return `<div class="wms-row ${done ? "done" : r === next ? "next" : ""}">
						<div><b>${esc(r.item_code)}</b> ${esc(r.item_name || "")}
						<div class="text-muted">${esc(where)} / ${esc(r.level || r.warehouse)}${
						r.tote ? " · 🧺 " + esc(r.tote) : ""
					}${r.orders > 1 ? " · " + __("for {0} orders", [r.orders]) : ""}</div></div>
						<div class="wms-count">${r.picked} / ${r.qty} ${esc(r.uom || "")}</div>
					</div>`;
				})
				.join("");
		} else {
			prompt = __("Choose a Pick List");
		}
		this.$body
			.find(".wms-prompt")
			.html(prompt)
			.find("[data-drop]")
			.on("click", () => {
				this.hand = this.at = null;
				this.render();
				this.focus();
			});
		this.render_offline(esc);
		this.render_practice(esc);
		this.$body
			.find(".wms-qty")
			.toggle(
				![
					"move",
					"history",
					"see",
					"problem",
					"tasks",
					"tools",
					"couriers",
					"vehicle",
				].includes(this.mode)
			);
		const $prompt = this.$body.find(".wms-prompt");
		$prompt.find("[data-damaged]").on("click", () => {
			this.damaged = !this.damaged;
			this.render();
			this.focus();
		});
		$prompt.find("[data-other]").on("click", () => {
			this.set_mode("returns");
			this.focus();
		});
		const $list = this.$body.find(".wms-list").html(list);
		const task = (e, key) => this.todo.rows[+$(e.currentTarget).attr(key)];
		$list.find("[data-start]").on("click", (e) => this.start_task(task(e, "data-start")));
		$list.find("[data-give]").on("click", (e) => this.give_task(task(e, "data-give")));
		$list.find("[data-put-back]").on("click", (e) => this.drop_task(task(e, "data-put-back")));
		$list
			.find("[data-close]")
			.on("click", (e) => this.close_box($(e.currentTarget).attr("data-close")));
		$list
			.find("[data-shelf]")
			.on("click", (e) => this.open_shelf($(e.currentTarget).attr("data-shelf")));
		$list.find("[data-shelf-qty]").on("change", (e) => {
			let v = e.currentTarget.value;
			if (flt(v) >= 1e7) {
				e.currentTarget.value = v = ""; // a scanner typed its code here
				this.fail(__("That was a code, not a quantity: scan it in the box above."));
			}
			this.shelf.rows[+$(e.currentTarget).attr("data-shelf-qty")].qty =
				v === "" ? null : Math.max(0, flt(v));
		});
		$list
			.find("[data-count]")
			.on("click", (e) => this.start_count($(e.currentTarget).attr("data-count")));
		$list
			.find("[data-label]")
			.on("click", (e) =>
				this.label_box(this.parcels.boxes[+$(e.currentTarget).attr("data-label")])
			);
		$list
			.find("[data-print]")
			.on("click", (e) => this.print_parcel($(e.currentTarget).attr("data-print")));
		$list.find("[data-vehicle]").on("click", () => this.edit_vehicle());
		$list.find("[data-older]").on("click", async () => {
			await this.on_history(this.history, this.history.limit * 2);
			this.render();
		});
		$list.find("[data-remove]").on("click", (e) => {
			this.lines.splice(+$(e.currentTarget).attr("data-remove"), 1);
			this.render();
		});
	}

	add_style() {
		if (document.getElementById("wms-scan-style")) return;
		$(`<style id="wms-scan-style">
			.wms-scan { max-width: 640px; margin: 0 auto; padding: 8px 12px 40px; }
			.wms-scan .wms-input input { font-size: 18px; height: 48px; }
			.wms-scan .wms-qty { max-width: 160px; }
			.wms-scan .wms-prompt { font-size: 15px; margin: 8px 0 12px; }
			.wms-scan .wms-practice, .wms-scan .wms-offline { margin-bottom: 8px; }
			.wms-scan .wms-offline:empty { display: none; }
			.wms-scan .wms-offline.on { padding: 10px 12px; border: 2px solid #d97706; border-radius: 8px; }
			.wms-scan .wms-practice.on { display: flex; gap: 14px; align-items: center; padding: 12px; margin-bottom: 12px;
				border: 2px dashed #d97706; border-radius: 8px; background: rgba(217, 119, 6, .08); }
			.wms-scan .wms-practice code { font-size: 15px; margin-right: 8px; }
			.wms-scan .wms-step { font-size: 15px; margin: 4px 0 8px; }
			.wms-scan .wms-qr:empty { display: none; }
			.wms-scan .wms-qr svg { display: block; background: #fff; padding: 4px; border-radius: 4px; }
			.wms-scan .wms-row { display: flex; justify-content: space-between; align-items: center; gap: 8px;
				padding: 10px 12px; border: 1px solid var(--border-color); border-radius: 8px; margin-bottom: 6px; }
			.wms-scan .wms-row.next { border-color: var(--primary); }
			.wms-scan .wms-row.done { opacity: .55; }
			.wms-scan .wms-put { font-size: 22px; line-height: 1.5; }
			.wms-scan .wms-box { font-size: 24px; font-weight: 700; min-width: 32px; text-align: center; }
			.wms-scan .wms-shelf-qty { width: 96px; height: 42px; font-size: 18px; text-align: right; }
			.wms-scan .wms-count { font-weight: 600; white-space: nowrap; }
		</style>`).appendTo("head");
	}
}
