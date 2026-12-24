"""Space on the map: the best spots for goods that arrive, booked levels, and a plan that empties half-used levels.

Each part has its own checkbox in WMS Settings, off by default, and each level follows its own WMS Settings."""

import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime

from warehouse_management.api.insights import _level_of, _where_enabled
from warehouse_management.api.route import distance, places
from warehouse_management.api.warehouse_3d import (
	_capacities,
	_levels_under,
	_locate,
	_permitted_warehouses,
	_require_view_permission,
	kg_per_unit,
	stock_by_uom,
	weights,
)
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _levels(warehouse, flag):
	"""{name: level} under `warehouse`, in floor order: those the user may see whose WMS Settings tick `flag`."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	allowed = _permitted_warehouses()
	levels = {lv.name: lv for lv in _levels_under(warehouse) if lv.name in allowed}
	on = set(_where_enabled(list(levels), lambda s: cint(s.get(flag))))
	if not on:
		frappe.throw(_("This is not enabled in WMS Settings here."), frappe.PermissionError)
	return {name: lv for name, lv in levels.items() if name in on}


def _item(item_code):
	item = frappe.db.get_value(
		"Item", item_code, ["stock_uom", "weight_per_unit", "weight_uom", "wt_bay_type"], as_dict=True
	)
	if not item:
		frappe.throw(_("Item {0} not found.").format(item_code))
	item.kg = kg_per_unit(item.stock_uom, item.weight_per_unit, item.weight_uom) or 0
	return item


def located(rows):
	"""Rows with a `warehouse` get the floor and slot it is on, so that the map can open it."""
	from warehouse_management.api.warehouse_3d import _locate

	where = _locate(list({r["warehouse"] for r in rows if r.get("warehouse")}))
	for r in rows:
		at = where.get(r.get("warehouse")) or {}
		r["floor"], r["slot"] = at.get("floor"), at.get("slot")
	return rows


class Shelves:
	"""What each level holds and what still fits, kept up to date while a plan is being made."""

	def __init__(self, levels):
		self.levels, names = levels, list(levels)
		self.level_of = _level_of(names)
		self.caps = _capacities(names or [""])
		self.qty = {
			lv: {uom: s["qty"] for uom, s in by_uom.items()}
			for lv, by_uom in stock_by_uom(self.level_of).items()
		}
		self.kg = {lv: w["kg"] for lv, w in weights(self.level_of).items()}
		self.rejected = set(
			frappe.get_all(
				"Warehouse", {"name": ["in", names or [""]], "is_rejected_warehouse": 1}, pluck="name"
			)
		)

	def empty(self, lv):
		return not any(self.qty.get(lv, {}).values())

	def fill(self, lv):
		"""0 to 1 by its fullest unit; None when stock is there without a capacity to measure it against."""
		if self.empty(lv):
			return 0.0
		caps = self.caps.get(lv, {})
		if any(q and not caps.get(uom) for uom, q in self.qty[lv].items()):
			return None
		return max(q / caps[uom] for uom, q in self.qty[lv].items() if q)

	def fits(self, lv, item, qty):
		level, cap = self.levels[lv], self.caps.get(lv, {}).get(item.stock_uom)
		if lv in self.rejected or (
			item.wt_bay_type and level.bay_type and item.wt_bay_type != level.bay_type
		):
			return False
		if cap:
			if self.qty.get(lv, {}).get(item.stock_uom, 0) + qty > cap:
				return False
		elif not self.empty(lv):
			return False  # no capacity to measure against: only an empty level counts as free
		return not flt(level.max_kg) or self.kg.get(lv, 0) + qty * item.kg <= flt(level.max_kg)

	def add(self, lv, item, qty):
		by_uom = self.qty.setdefault(lv, {})
		by_uom[item.stock_uom] = flt(by_uom.get(item.stock_uom, 0) + qty, 6)
		self.kg[lv] = self.kg.get(lv, 0) + qty * item.kg


# ── best spot ──────────────────────────────────────────────


@frappe.whitelist()
def get_best_spots(warehouse: str, item_code: str, qty: float = 1):
	"""The levels that can take `qty` of the item, the best first: [{warehouse, slot, floor, text}]."""
	levels = _levels(warehouse, "enable_best_spot")
	settings, qty = settings_for(warehouse), flt(qty)
	if qty <= 0:
		frappe.throw(_("Qty must be greater than 0."))
	item, shelves = _item(item_code), Shelves(levels)
	taken = booked(levels)
	same = {
		shelves.level_of[b]
		for b in frappe.get_all(
			"Bin",
			{"item_code": item_code, "actual_qty": [">", 0], "warehouse": ["in", list(shelves.level_of)]},
			pluck="warehouse",
		)
	}
	free = [
		lv
		for lv in levels
		if (lv not in taken or taken[lv].item_code == item_code) and shelves.fits(lv, item, qty)
	]
	at = places(free + ([settings.route_start] if settings.get("route_start") else []))
	start = at.get(settings.get("route_start"))
	near = {lv: distance(start, at.get(lv)) if start else i for i, lv in enumerate(free)}
	mine = {lv: lv in taken for lv in free}  # booked for exactly this item
	rank = {
		"Emptiest": lambda lv: (not mine[lv], shelves.fill(lv) or 0, near[lv]),
		"Same Item": lambda lv: (not mine[lv], lv not in same, near[lv]),
	}.get(settings.best_spot_prefer, lambda lv: (not mine[lv], near[lv]))
	best = sorted(free, key=rank)[: cint(settings.best_spot_count) or 5]
	where = _locate(best)
	return [
		{
			"warehouse": lv,
			"label": levels[lv].label,
			"floor": where[lv]["floor"],
			"slot": where[lv]["slot"],
			"text": _("Booked for it")
			if mine[lv]
			else _("Has this item, with room")
			if lv in same
			else _("Empty")
			if shelves.empty(lv)
			else _("{0}% full").format(round((shelves.fill(lv) or 0) * 100)),
		}
		for lv in best
	]


# ── bookings ───────────────────────────────────────────────


def booked(levels):
	"""{level: its running Level Booking}, where booking is enabled"""
	rows = {
		b.location: b
		for b in frappe.get_all(
			"Level Booking",
			{"location": ["in", list(levels) or [""]], "status": "Booked", "until": [">", now_datetime()]},
			["name", "location", "booked_for", "item_code", "qty", "until", "owner"],
			order_by="until",
		)
	}
	return {lv: rows[lv] for lv in _where_enabled(list(rows), lambda s: cint(s.get("enable_bookings")))}


@frappe.whitelist()
def get_bookings(warehouse: str):
	"""The running bookings under `warehouse`, the one that ends first on top."""
	levels = _levels(warehouse, "enable_bookings")
	frappe.has_permission("Level Booking", "read", throw=True)
	rows = sorted(booked(levels).values(), key=lambda b: b.until)
	where = _locate([b.location for b in rows])
	return [
		{
			**b,
			"by": frappe.utils.get_fullname(b.owner),
			"label": levels[b.location].label,
			"floor": where[b.location]["floor"],
			"slot": where[b.location]["slot"],
		}
		for b in rows
	]


@frappe.whitelist(methods=["POST"])
def book(
	levels: str | list,
	booked_for: str | None = None,
	hours: float = 0,
	item_code: str | None = None,
	qty: float = 0,
):
	"""Book these levels, all or none. Without `hours` the WMS Settings say how long."""
	levels = json.loads(levels) if isinstance(levels, str) and levels.startswith("[") else levels
	names = []
	for level in [levels] if isinstance(levels, str) else levels:
		frappe.has_permission("Warehouse", "read", level, throw=True)
		doc = frappe.new_doc("Level Booking")
		doc.update({"location": level, "booked_for": booked_for, "item_code": item_code, "qty": flt(qty)})
		if flt(hours) > 0:
			doc.until = add_to_date(now_datetime(), hours=flt(hours))
		names.append(doc.insert().name)
	return names


@frappe.whitelist(methods=["POST"])
def end_booking(name: str, arrived: int = 0):
	doc = frappe.get_doc("Level Booking", name)
	doc.status = "Arrived" if cint(arrived) else "Released"
	doc.save()
	return doc.status


def warn_booked(doc, incoming):
	"""Stock posted to a level that is booked for something else: say so, but let it through."""
	taken = booked({level for level, _item_code in incoming})
	for level, item_code in sorted(incoming):
		b = taken.get(level)
		if b and b.item_code != item_code:
			frappe.msgprint(
				_("{0} is booked until {1} for {2}.").format(
					frappe.bold(level),
					frappe.utils.format_datetime(get_datetime(b.until)),
					frappe.utils.escape_html(b.booked_for or b.item_code or b.owner),
				),
				title=_("Booked level"),
				indicator="orange",
			)


# ── tidy-up plan ───────────────────────────────────────────


@frappe.whitelist()
def get_tidy_plan(warehouse: str):
	"""Moves that empty half-used levels into others with room: {moves, freed}. Only levels whose stock is all free to
	move are emptied; picking levels, totes and booked levels are left alone. Each move is posted from the Move dialog."""
	from warehouse_management.api.refill import _stock

	levels = _levels(warehouse, "enable_tidy_up")
	settings = settings_for(warehouse)
	limit, most = flt(settings.tidy_half_full) / 100 or 0.5, cint(settings.tidy_max_moves) or 12
	shelves, taken = Shelves(levels), booked(levels)
	items = set(
		frappe.get_all("Bin", {"warehouse": ["in", list(levels)], "actual_qty": [">", 0]}, pluck="item_code")
	)
	on, held = {}, set()
	for b in _stock(items):
		if b.level in levels:
			on.setdefault(b.level, []).append(b)
			if b.tote or b.rejected or flt(b.free, 6) < flt(b.actual_qty, 6):
				held.add(b.level)
	keep = held | set(taken) | set(frappe.get_all("Refill Rule", {"disabled": 0}, pluck="warehouse"))
	info = {i: _item(i) for i in items}
	at = places(levels)
	has = {(b.item_code, lv) for lv, rows in on.items() for b in rows}
	sources = sorted(
		(lv for lv in on if lv not in keep and 0 < (shelves.fill(lv) or 0) <= limit),
		key=lambda lv: shelves.fill(lv),
	)
	moves, freed, targets = [], [], set()
	for source in sources:
		if source in targets:
			continue
		plan = []
		for b in on[source]:
			item, qty = info[b.item_code], flt(b.actual_qty)
			options = [
				lv
				for lv in on
				if lv != source and lv not in freed and lv not in taken and shelves.fits(lv, item, qty)
			]
			if not options:
				break
			# next to its own kind, then the fullest, then the nearest
			target = min(
				options,
				key=lambda lv: (
					(b.item_code, lv) not in has,
					-(shelves.fill(lv) or 0),
					distance(at.get(source), at.get(lv)),
				),
			)
			shelves.add(target, item, qty)
			plan.append((b, target, item, qty))
		if len(plan) < len(on[source]) or len(moves) + len(plan) > most:
			for _b, target, item, qty in plan:
				shelves.add(target, item, -qty)
			continue
		freed.append(source)
		targets.update(target for _b, target, _i, _q in plan)
		has.update((b.item_code, target) for b, target, _i, _q in plan)
		moves += [
			{"item_code": b.item_code, "qty": qty, "uom": item.stock_uom, "source": source, "target": target}
			for b, target, item, qty in plan
		]
	where = _locate({m[k] for m in moves for k in ("source", "target")})
	names = dict(
		frappe.get_all(
			"Item",
			{"name": ["in", [m["item_code"] for m in moves] or [""]]},
			["name", "item_name"],
			as_list=1,
		)
	)
	for m in moves:
		m.update(
			item_name=names[m["item_code"]],
			source_label=levels[m["source"]].label,
			target_label=levels[m["target"]].label,
			floor=where[m["source"]]["floor"],
			slot=where[m["source"]]["slot"],
		)
	return {"moves": moves, "freed": [levels[lv].label for lv in freed]}
