"""Replenishment: keep the picking levels full from the rest of the building.

A Refill Rule gives an item its picking level, a minimum and a maximum. The moves are worked out from live stock each
time the list opens, so nothing goes stale, and each one is posted as a Material Transfer from the Refill task of WMS
Scan. Off until Enable Replenishment is ticked in the WMS Settings of the picking level."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.scan import _target_warehouse, post_transfer
from warehouse_management.api.shop import settle, till_places, work_out
from warehouse_management.api.warehouse_3d import (
	_floor_bounds,
	_locate,
	_permitted_warehouses,
	_require_view_permission,
	totes_at,
)
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_names
from warehouse_management.warehouse_rules import location_of


def _enabled(levels):
	return set(_where_enabled(levels, lambda s: cint(s.get("enable_replenishment"))))


def _open_picks(items):
	"""{(item, warehouse, batch or ""): (already taken off the shelf, taken or still planned)} over the open Pick Lists.
	ERPNext's balance still includes both until the goods are delivered."""
	rows = frappe.db.sql(
		"""
		SELECT i.item_code, i.warehouse, IFNULL(i.batch_no, '') AS batch_no,
			SUM(GREATEST(i.picked_qty - i.delivered_qty - i.transferred_qty, 0)) AS taken,
			SUM(GREATEST(
				IF(p.docstatus = 1, i.picked_qty, GREATEST(i.stock_qty, i.picked_qty))
				- i.delivered_qty - i.transferred_qty, 0
			)) AS planned
		FROM `tabPick List Item` i JOIN `tabPick List` p ON p.name = i.parent
		WHERE p.docstatus < 2 AND p.status != 'Completed' AND i.item_code IN %(items)s
		GROUP BY i.item_code, i.warehouse, IFNULL(i.batch_no, '')
	""",
		{"items": tuple(items)},
		as_dict=True,
	)
	return {(r.item_code, r.warehouse, r.batch_no): (flt(r.taken), flt(r.planned)) for r in rows}


def _stock(items):
	"""Each item's stock per storage level and tote: `have` is what is physically there, `free` what may be moved away
	(not promised to an order, a Stock Hold or an open Pick List)."""
	if not items:
		return []
	bins = frappe.db.sql(
		"""
		SELECT b.item_code, b.warehouse, b.company, b.actual_qty,
			GREATEST(IFNULL(b.reserved_qty, 0), IFNULL(b.reserved_stock, 0), 0) AS reserved,
			w.is_rejected_warehouse AS rejected, IFNULL(t.location, b.warehouse) AS level, t.name AS tote,
			i.has_batch_no
		FROM `tabBin` b
		JOIN `tabItem` i ON i.name = b.item_code
		JOIN `tabWarehouse` w ON w.name = b.warehouse AND w.disabled = 0
		LEFT JOIN `tabStorage Bin` t ON t.warehouse = b.warehouse AND t.disabled = 0
		WHERE b.item_code IN %(items)s AND b.actual_qty > 0
			AND (w.wt_warehouse_type = 'Level' OR IFNULL(t.location, '') != '')
	""",
		{"items": tuple(items)},
		as_dict=True,
	)
	picks = _open_picks(items)
	taken, planned = {}, {}
	for (item, wh, _batch), (t, p) in picks.items():
		taken[item, wh] = taken.get((item, wh), 0) + t
		planned[item, wh] = planned.get((item, wh), 0) + p
	held = {}
	for h in frappe.get_all(
		"Stock Hold",
		{"item_code": ["in", list(items)], "status": "Active", "expires_at": [">", now_datetime()]},
		["item_code", "warehouse", "qty"],
	):
		held[h.item_code, h.warehouse] = held.get((h.item_code, h.warehouse), 0) + flt(h.qty)
	for b in bins:
		key = (b.item_code, b.warehouse)
		b.have = flt(b.actual_qty) - taken.get(key, 0)
		# a pick for an order usually shows in both, so the larger one counts, not their sum
		b.held = held.get(key, 0)
		b.free = flt(b.actual_qty) - max(flt(b.reserved), planned.get(key, 0)) - b.held
	return bins


def _add_batches(bins):
	"""`batches` on each of these batch items' bins: the usable ones, with how much of each is free."""
	if not bins:
		return
	from erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle import get_auto_batch_nos

	at = {}
	for b in bins:
		b.batches = []
		at.setdefault(b.item_code, {})[b.warehouse] = b
	picks = _open_picks(at)
	for item, by_warehouse in at.items():  # ERPNext takes one item at a time here
		for f in get_auto_batch_nos(frappe._dict(item_code=item, warehouse=list(by_warehouse))):
			expiry = frappe.db.get_value("Batch", f.batch_no, "expiry_date", cache=True)
			if expiry and getdate(expiry) < getdate(nowdate()):
				continue
			free = flt(f.qty) - picks.get((item, f.warehouse, f.batch_no), (0, 0))[1]
			by_warehouse[f.warehouse].batches.append(frappe._dict(name=f.batch_no, expiry=expiry, free=free))


def _building_of(levels):
	"""{level: its Building} (levels outside a Building are left out)."""
	return dict(
		frappe.db.sql(
			"""
			SELECT h.name, a.name FROM `tabWarehouse` h
			JOIN `tabWarehouse` a ON a.lft <= h.lft AND a.rgt >= h.rgt AND a.wt_warehouse_type = 'Building'
			WHERE h.name IN %(levels)s ORDER BY a.lft
		""",
			{"levels": tuple(levels) or ("",)},
		)
	)


def reachable(targets, sources):
	"""A test (target, source): may the target level be refilled from the source? Yes within one building, and from what
	is under Refill From of the WMS Settings the target follows (a shop that is filled from the main warehouse)."""
	building = _building_of({*targets, *sources})
	extra = {
		t: frappe.get_cached_doc("WMS Settings", ws).get("refill_from")
		for t, ws in settings_names(targets).items()
		if ws
	}
	under = {}
	for place in {p for p in extra.values() if p}:
		b = _floor_bounds(place)
		under[place] = set(
			frappe.get_all(
				"Warehouse",
				{"name": ["in", list(sources) or [""]], "lft": [">=", b.lft], "rgt": ["<=", b.rgt]},
				pluck="name",
			)
		)
	return lambda t, s: building.get(t) == building.get(s) or s in under.get(extra.get(t), ())


def _plan(rules):
	"""(moves, short): what to carry where. The emptiest level is served first; stock comes from the same building (or
	from Refill From), first the batch that expires first, then the nearest: the same floor, the same building, elsewhere;
	then the smallest remainder (it frees a location)."""
	stock = _stock({r.item_code for r in rules})
	faces = {
		(r.item_code, r.warehouse)
		for r in frappe.get_all("Refill Rule", {"disabled": 0}, ["item_code", "warehouse"])
	}
	have = {}
	for b in stock:
		have[b.item_code, b.level] = have.get((b.item_code, b.level), 0) + b.have
	for shelf in work_out(
		{r.item_code for r in rules}
	):  # in a shop the stock is not on the shelf's own warehouse
		have[shelf.item_code, shelf.warehouse] = shelf.qty
	due = []
	for r in rules:
		r.have = max(have.get((r.item_code, r.warehouse), 0), 0)
		if r.have <= flt(r.min_qty) or (r.refilling and r.have < flt(r.max_qty)):
			due.append(r)
	due.sort(key=lambda r: (r.have / r.max_qty, r.item_code, r.warehouse))

	allowed = _permitted_warehouses()
	wanted = {r.item_code for r in due}
	sources = {}
	for b in stock:
		if (
			b.item_code not in wanted
			or (b.item_code, b.level) in faces
			or b.rejected
			or b.level not in allowed
		):
			continue
		sources.setdefault(b.item_code, []).append(b)
	_add_batches([b for bs in sources.values() for b in bs if b.has_batch_no])
	levels = {r.warehouse for r in due} | {b.level for bs in sources.values() for b in bs}
	building, where = _building_of(levels), _locate(list(levels))
	near = reachable({r.warehouse for r in due}, {b.level for bs in sources.values() for b in bs})

	moves, short = [], []
	for r in due:
		need = flt(r.max_qty) - r.have
		options = []
		for b in sources.get(r.item_code, []):
			if b.company != r.company or not near(r.warehouse, b.level):
				continue
			far = (
				building.get(b.level) != building.get(r.warehouse),
				where[b.level]["floor"] != where[r.warehouse]["floor"],
			)
			lots = b.batches if b.has_batch_no else [frappe._dict(name=None, expiry=None, free=b.free)]
			for lot in lots:
				options.append(((getdate(lot.expiry or "9999-12-31"), far, b.free, b.warehouse), b, lot))
		options.sort(key=lambda o: o[0])
		for _key, b, lot in options:
			qty = flt(min(need, b.free, lot.free), 6)
			if qty <= 0:
				continue
			need -= qty
			b.free -= qty
			if lot.name:
				lot.free -= qty
			moves.append(
				{
					"item_code": r.item_code,
					"item_name": r.item_name,
					"uom": r.stock_uom,
					"has_serial_no": r.has_serial_no,
					"has_batch_no": r.has_batch_no,
					"batch_no": lot.name,
					"qty": qty,
					"source": b.warehouse,
					"source_label": b.tote or b.level,
					"source_place": _place(where[b.level], b.level),
					"tote": b.tote,
					"target": r.warehouse,
					"target_place": _place(where[r.warehouse], r.warehouse),
					"have": r.have,
					"max": flt(r.max_qty),
				}
			)
		if flt(r.max_qty) - need <= flt(r.min_qty):  # still due after every move there is
			short.append(
				{
					"item_code": r.item_code,
					"item_name": r.item_name,
					"uom": r.stock_uom,
					"target": r.warehouse,
					"have": r.have,
					"missing": need,
				}
			)
	return moves, short


def _place(loc, level):
	return [p for p in (loc["floor_name"], *loc["zone_path"], loc["slot_label"], level) if p]


@frappe.whitelist()
def get_refills(warehouse: str | None = None):
	"""The refill moves to do now, optionally only for the picking levels under `warehouse`, and what cannot be refilled."""
	_require_view_permission()
	if not frappe.db.exists("WMS Settings", {"enable_replenishment": 1}):
		frappe.throw(_("Replenishment is not enabled in WMS Settings."), frappe.PermissionError)
	rules = frappe.get_list(
		"Refill Rule",
		filters={"disabled": 0},
		fields=[
			"item_code",
			"item_name",
			"stock_uom",
			"warehouse",
			"company",
			"min_qty",
			"max_qty",
			"refilling",
		],
		limit_page_length=0,
	)
	bounds = frappe._dict(lft=0, rgt=0)
	if warehouse:
		frappe.has_permission("Warehouse", "read", warehouse, throw=True)
		bounds = _floor_bounds(warehouse)
	level = {
		w.name: w
		for w in frappe.get_all(
			"Warehouse",
			{"name": ["in", list({r.warehouse for r in rules}) or [""]], "disabled": 0},
			["name", "lft", "rgt"],
		)
	}
	on = _enabled(list(level))
	tracked = {
		i.name: i
		for i in frappe.get_all(
			"Item",
			{"name": ["in", list({r.item_code for r in rules}) or [""]], "disabled": 0},
			["name", "has_serial_no", "has_batch_no"],
		)
	}
	rules = [r for r in rules if r.warehouse in on and r.item_code in tracked]
	for r in rules:
		r.has_serial_no, r.has_batch_no = (
			tracked[r.item_code].has_serial_no,
			tracked[r.item_code].has_batch_no,
		)
	# planned over every rule before the area is cut out: two areas must not be sent to the same stock
	moves, short = _plan(rules)

	def inside(row):
		w = level[row["target"]]
		return not warehouse or (w.lft >= bounds.lft and w.rgt <= bounds.rgt)

	return {"moves": [m for m in moves if inside(m)], "short": [s for s in short if inside(s)]}


@frappe.whitelist(methods=["POST"])
def refill(
	item_code: str,
	source: str,
	target: str,
	qty: float = 0,
	serial_no: str | None = None,
	batch_no: str | None = None,
):
	"""Post one refill: `qty` (or the serial nos, one per line) from the warehouse `source` to the scanned level or tote."""
	_require_view_permission()
	company = frappe.db.get_value("Warehouse", source, "company")
	if not company:
		frappe.throw(_("Scan where the stock comes from first."))
	frappe.has_permission("Warehouse", "read", source, throw=True)
	level = location_of(_target_warehouse(target, company))
	# locked, so two people sent to the same level cannot both fill it
	rule = frappe.db.get_value(
		"Refill Rule",
		{"item_code": item_code, "warehouse": level, "disabled": 0},
		["name", "max_qty", "stock_uom"],
		as_dict=True,
		for_update=True,
	)
	if not rule:
		frappe.throw(
			_("{0} is not refilled at {1}. Scan the picking level on the list.").format(
				frappe.bold(item_code), frappe.bold(level)
			),
			title=_("Wrong level"),
		)
	if not _enabled([level]):
		frappe.throw(_("Replenishment is not enabled in WMS Settings."), frappe.PermissionError)
	item = frappe.get_cached_value("Item", item_code, ["has_serial_no", "has_batch_no"], as_dict=True)
	serials = [s.strip() for s in (serial_no or "").splitlines() if s.strip()]
	if item.has_serial_no and not serials:
		frappe.throw(_("Scan the serial nos of {0}.").format(item_code))
	if item.has_batch_no and not batch_no and not serials:
		frappe.throw(_("Scan the batch of {0}.").format(item_code))
	qty = len(set(serials)) if serials else flt(qty)
	if qty <= 0:
		frappe.throw(_("Qty must be greater than 0."))

	# in a shop the goods go to the warehouse the till sells from, and the shelf gets its share of it
	place = till_places([level]).get(level)
	stock = [b for b in _stock({item_code}) if b.company == company]
	here = next((b for b in stock if b.warehouse == source), None)
	if (
		not here
		or location_of(source) == level
		or not reachable({level}, {location_of(source)})(level, location_of(source))
	):
		frappe.throw(_("{0} cannot be taken from {1}.").format(frappe.bold(item_code), frappe.bold(source)))
	if qty > here.free:
		frappe.throw(
			_("Only {0} {1} can be taken from {2}; the rest is promised to orders or picks.").format(
				f"{max(here.free, 0):g}", rule.stock_uom, frappe.bold(source)
			),
			title=_("Not enough free stock"),
		)
	# read with a lock: a plain read would miss a refill that was posted while this one waited for the rule
	now = frappe.db.get_values(
		"Bin",
		{"item_code": item_code, "warehouse": ["in", [level, *totes_at([level])]]},
		["warehouse", "actual_qty"],
		as_dict=True,
		for_update=True,
	)
	taken = sum(flt(b.actual_qty) - b.have for b in stock if b.level == level)
	have = sum(flt(b.actual_qty) for b in now) - taken
	if place:
		have = next(r.qty for r in work_out({item_code}, lock=True) if r.warehouse == level)
	room = flt(rule.max_qty) - have
	if qty > room:
		frappe.throw(
			_("{0} has room for {1} {2} more. Refresh the list; it may have been refilled already.").format(
				frappe.bold(level), f"{max(room, 0):g}", rule.stock_uom
			),
			title=_("Above the maximum"),
		)
	line = {
		"item_code": item_code,
		"qty": qty,
		"target": target,
		"serial_no": "\n".join(serials),
		"batch_no": batch_no,
	}
	entry = post_transfer(source, [line], _("Refill (WMS Scan)"), to=place)
	if place:
		settle(item_code, lambda r: {"qty": have + qty} if r.warehouse == level else None)
	# one trip can lift the level above its minimum: keep it on the list until it is full
	frappe.db.set_value("Refill Rule", rule.name, "refilling", cint(qty < room), update_modified=False)
	return {"stock_entry": entry, "level": level, "qty": qty}
