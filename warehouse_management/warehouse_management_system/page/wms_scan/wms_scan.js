/* WMS Scan: put away, move totes, refill, pick, sort, pack, count and look up history by scanning. Works with a hardware scanner (types the code and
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

class WmsScan {
	constructor(page) {
		this.page = page;
		this.reset();
		this.$body = $(`
			<div class="wms-scan">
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
			get_query: () => ({ filters: { is_group: 0, disabled: 0 } }),
		});
		this.pick_field = page.add_field({
			fieldname: "pick_list",
			fieldtype: "Link",
			options: "Pick List",
			label: __("Pick List"),
			get_query: () => ({ filters: { docstatus: 0 } }),
			change: () => this.load_pick(),
		});
		this.wave_field = page.add_field({
			fieldname: "wave",
			fieldtype: "Link",
			options: "Pick List",
			label: __("Picked Wave"),
			get_query: () => ({
				filters: { docstatus: 1, purpose: "Delivery", status: ["!=", "Completed"] },
			}),
			change: () => this.load_sort(),
		});
		this.pack_field = page.add_field({
			fieldname: "delivery_note",
			fieldtype: "Link",
			options: "Delivery Note",
			label: __("Delivery Note"),
			get_query: () => ({ filters: { docstatus: 0 } }),
			change: () => this.load_pack(),
		});
		this.count_field = page.add_field({
			fieldname: "cycle_count",
			fieldtype: "Link",
			options: "Cycle Count",
			label: __("Cycle Count"),
			get_query: () => ({ filters: { docstatus: 0, status: "Counting" } }),
			change: () => this.load_count(),
		});

		this.area_field = page.add_field({
			fieldname: "area",
			fieldtype: "Link",
			options: "Warehouse",
			label: __("Area"),
			get_query: () => ({ filters: { is_group: 1, disabled: 0 } }),
			change: () => this.load_refill(),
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

		frappe.db
			.get_value("WMS Settings", { is_default: 1 }, "default_putaway_source")
			.then(({ message }) => {
				const wh = message && message.default_putaway_source;
				if (wh && !this.source_field.get_value()) this.source_field.set_value(wh);
			});
		this.set_mode("putaway");
	}

	tasks(on = {}) {
		return [
			{ value: "putaway", label: __("Put away") },
			{ value: "move", label: __("Move tote") },
			...(on.refill ? [{ value: "refill", label: __("Refill") }] : []),
			{ value: "pick", label: __("Pick") },
			...(on.sort ? [{ value: "sort", label: __("Sort") }] : []),
			{ value: "pack", label: __("Pack") },
			{ value: "count", label: __("Count") },
			...(on.history ? [{ value: "history", label: __("Where did it go?") }] : []),
		];
	}

	// Another page can open a task: frappe.route_options = { task: "pick", pick_list }
	async show() {
		const { task, pick_list } = frappe.route_options || {};
		frappe.route_options = null;
		// they are in the address too: a reload must not reopen a pick that is finished by then
		if (task) history.replaceState(null, "", location.pathname);
		await this.load_tasks();
		if (task) this.open_task(task, pick_list);
	}

	open_task(task, pick_list) {
		this.mode_field.set_value(task);
		(task === "sort" ? this.wave_field : this.pick_field).set_value(pick_list);
	}

	// Offered only while some WMS Settings has them enabled; the server checks each warehouse's own
	async load_tasks() {
		const count = (field) => frappe.db.count("WMS Settings", { filters: { [field]: 1 } });
		const flags = {
			refill: "enable_replenishment",
			sort: "enable_wave_picking",
			history: "enable_item_history",
		};
		const counts = await Promise.all(Object.values(flags).map(count));
		const on = Object.fromEntries(Object.keys(flags).map((task, i) => [task, counts[i] > 0]));
		if (JSON.stringify(on) === JSON.stringify(this.on)) return;
		this.on = on;
		const mode = this.mode in on && !on[this.mode] ? "putaway" : this.mode;
		this.mode_field.df.options = this.tasks(on);
		this.mode_field.refresh();
		this.mode_field.set_value(mode);
	}

	reset() {
		this.item = null; // put-away: the scanned item waiting for its location
		this.lines = []; // put-away: lines ready to post
		this.tote = null; // move: the scanned tote
		this.at = null; // pick: the level or tote the picker is standing at
		this.pick = null; // pick: rows from the server
		this.count = null; // count: rows as a counter sees them (no expected quantities)
		this.pack = null; // pack: delivery lines and the open package
		this.refill = null; // refill: the moves to do
		this.hand = null; // refill: what was taken and waits for its picking level
		this.sort = null; // sort: the boxes of a picked wave
		this.placed = null; // sort: where the last scan goes
		this.sorted_serials = new Set();
		this.history = null; // history: the story of the last scan
	}

	set_mode(mode) {
		this.mode = mode;
		this.reset();
		this.source_field.$wrapper.toggle(mode === "putaway");
		this.pick_field.$wrapper.toggle(mode === "pick");
		this.wave_field.$wrapper.toggle(mode === "sort");
		this.count_field.$wrapper.toggle(mode === "count");
		this.pack_field.$wrapper.toggle(mode === "pack");
		this.area_field.$wrapper.toggle(mode === "refill");
		this.page.clear_primary_action();
		if (mode === "putaway") {
			this.page.set_primary_action(__("Post"), () => this.post_putaway());
		} else if (mode === "pick") {
			this.page.set_primary_action(__("Finish Pick"), () => this.finish_pick());
			this.load_pick();
		} else if (mode === "count") {
			this.load_count();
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
				const r = await frappe.call({
					method: WMS_API + "resolve",
					args: { code: this.queue.shift() },
				});
				this.failed = false;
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
			const r = await frappe.call({
				method: WMS_API + "suggest_putaway",
				args: { item_code: s.item_code, qty: this.qty.get_value() || 1 },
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
		const r = await frappe.call({
			method: WMS_API + "putaway",
			args: { source_warehouse: this.source_field.get_value(), lines: this.lines },
			freeze: true,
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

	// ── move tote ──────────────────────────────────────
	async on_move(s) {
		if (s.kind === "tote") {
			this.tote = s;
			return;
		}
		if (s.kind !== "location") return this.fail(__("Scan a tote, then its new location."));
		if (!this.tote) return this.fail(__("Scan the tote first."));
		const r = await frappe.call({
			method: WMS_API + "move_tote",
			args: { storage_bin: this.tote.code, location: s.code },
		});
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
			args: { warehouse: this.area_field.get_value() || null },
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
					"not enough free stock in this building"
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
		const name = this.count_field.get_value();
		this.count = null;
		if (name) {
			const r = await frappe.call({
				method: WMS_API + "get_count",
				args: { cycle_count: name },
			});
			this.count = r.message;
		}
		this.render();
		this.focus();
	}

	async on_count(s) {
		if (!this.count) return this.fail(__("Choose the Cycle Count first."));
		if (s.kind === "location" || s.kind === "tote") {
			this.at = s;
			return;
		}
		if (!this.at) return this.fail(__("Scan the location or tote first."));
		await frappe.call({
			method: WMS_API + "record_count",
			args: {
				cycle_count: this.count.name,
				code: s.code,
				warehouse: this.at.warehouse,
				qty: this.qty.get_value() || 1,
			},
		});
		frappe.utils.play_sound("click");
		this.qty.set_value(1);
		const r = await frappe.call({
			method: WMS_API + "get_count",
			args: { cycle_count: this.count.name },
		});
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

	// ── view ───────────────────────────────────────────
	render() {
		const esc = frappe.utils.escape_html;
		let prompt = "";
		let list = "";
		if (this.mode === "putaway") {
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
				prompt = __("Choose a Cycle Count");
			} else {
				prompt = this.at
					? __("At {0}: scan what is there", [`<b>${esc(this.at.label)}</b>`])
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
		this.$body.find(".wms-qty").toggle(!["move", "history"].includes(this.mode));
		const $list = this.$body.find(".wms-list").html(list);
		$list
			.find("[data-close]")
			.on("click", (e) => this.close_box($(e.currentTarget).attr("data-close")));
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
			.wms-scan .wms-row { display: flex; justify-content: space-between; align-items: center; gap: 8px;
				padding: 10px 12px; border: 1px solid var(--border-color); border-radius: 8px; margin-bottom: 6px; }
			.wms-scan .wms-row.next { border-color: var(--primary); }
			.wms-scan .wms-row.done { opacity: .55; }
			.wms-scan .wms-put { font-size: 22px; line-height: 1.5; }
			.wms-scan .wms-box { font-size: 24px; font-weight: 700; min-width: 32px; text-align: center; }
			.wms-scan .wms-count { font-weight: 600; white-space: nowrap; }
		</style>`).appendTo("head");
	}
}
