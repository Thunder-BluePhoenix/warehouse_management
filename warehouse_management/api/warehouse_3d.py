import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from warehouse_management.api.shop import shelf_items, work_out
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
	settings_names,
)

# Security model (see docs/research/areas/11-codebase-platform.md §6.3):
# - access comes from ERPNext's own permissions (Role Permission Manager), not a hard-coded role list:
#   view = read on Warehouse and Bin (the viewer shows stock); edit = write on Warehouse (what saving needs anyway);
# - every state-changing endpoint is POST-only, so Frappe enforces CSRF and commits the request itself;
# - writes go through Document.save()/insert()/delete_doc without ignore_permissions, so DocType
#   permissions, User Permissions (Company/Warehouse) and Version history (track_changes) all apply;
# - reads return only warehouses frappe.get_list lets the user see.


def can_view():
	return bool(frappe.has_permission("Warehouse", "read") and frappe.has_permission("Bin", "read"))


def can_edit():
	return bool(frappe.has_permission("Warehouse", "write"))


def _require_view_permission():
	"""Raise PermissionError unless the user may read warehouses and their stock."""
	if not can_view():
		frappe.throw(
			_("You need read access to Warehouse and Bin to view Warehouse 3D."), frappe.PermissionError
		)


def _require_edit_permission():
	"""Raise PermissionError unless the user may change warehouses."""
	if not can_edit():
		frappe.throw(
			_(
				"You need write access to Warehouse to edit floor plans, slot configuration or UOM capacities."
			),
			frappe.PermissionError,
		)


def _permitted_warehouses():
	# ponytail: one list query per call; cache per request if warehouse counts reach the tens of thousands
	return set(frappe.get_list("Warehouse", pluck="name", limit_page_length=0))


def _get_doc_for_write(warehouse):
	_require_edit_permission()
	doc = frappe.get_doc("Warehouse", warehouse)
	doc.check_permission("write")
	return doc


def _flt(v):
	try:
		return float(v)
	except (TypeError, ValueError):
		return 0.0


def _int(v):
	try:
		return int(v)
	except (TypeError, ValueError):
		return 0


ROLES = ("Building", "Floor", "Zone", "Slot", "Level")  # roles a user can assign
TOTE = "Tote"  # system role of a Storage Bin's own warehouse; set by Storage Bin, never by hand
# Optional per-warehouse settings the Manage Warehouses form can edit (all Custom Fields, see fixtures)
EXTRA_FIELDS = (
	"wt_render_mode",
	"wt_bay_type",
	"wt_max_weight_kg",
	"wt_weight_limit_action",
	"wt_length",
	"wt_breadth",
	"wt_split_from",
	"custom_wms_settings",
	"wt_pos_x",
	"wt_pos_y",
	"wt_rotation",
	"wt_placed",
	"wt_sells_from",
	"wt_floor_no",
	"wt_fixture",
	"wt_colour",
)


def _uom_to_kg(uom):
	"""kg in one unit of `uom` (via ERPNext's UOM Conversion Factor), or None if it isn't a weight unit."""
	from erpnext.stock.doctype.item.item import get_uom_conv_factor

	cache = frappe.flags.setdefault("wt3d_uom_kg", {})  # per-request cache
	if uom not in cache:
		cache[uom] = (flt(get_uom_conv_factor(uom, "Kg")) or None) if uom else None
	return cache[uom]


def kg_per_unit(stock_uom, weight_per_unit=None, weight_uom=None):
	"""kg in one stock unit of an item: its stock UOM is a weight, or Item.weight_per_unit/weight_uom is set."""
	factor = _uom_to_kg(stock_uom)
	if factor:
		return factor
	if flt(weight_per_unit) and weight_uom:
		unit = _uom_to_kg(weight_uom)
		return flt(weight_per_unit) * unit if unit else None
	return None


def totes_at(levels):
	"""{tote warehouse: (level, Storage Bin id)} for the enabled totes sitting on these levels."""
	if not levels:
		return {}
	return {
		t.warehouse: (t.location, t.name)
		for t in frappe.get_all(
			"Storage Bin",
			filters={"location": ["in", list(levels)], "disabled": 0, "warehouse": ["is", "set"]},
			fields=["name", "warehouse", "location"],
		)
	}


def _floor_bounds(floor):
	bounds = frappe.db.get_value("Warehouse", floor, ["lft", "rgt"], as_dict=True)
	if not bounds:
		frappe.throw(_("Warehouse {0} not found").format(floor))
	return bounds


@frappe.whitelist()
def get_companies():
	_require_view_permission()
	return frappe.get_list("Company", fields=["name", "abbr"], order_by="name asc")


@frappe.whitelist()
def get_warehouse_groups(company: str | None = None):
	"""Return all Floor warehouses grouped under their Building."""
	_require_view_permission()
	params = []
	company_filter = ""
	if company:
		company_filter = "AND w.company = %s "
		params.append(company)

	query = (
		"SELECT "
		"w.name AS id, "
		"w.warehouse_name AS name, "
		"w.parent_warehouse AS parent_id, "
		"pw.warehouse_name AS parent_name, "
		"COALESCE(w.wt_render_mode, 'Rack') AS render_mode, "
		"(SELECT COUNT(*) FROM `tabWarehouse` slot "
		" WHERE slot.lft > w.lft AND slot.rgt < w.rgt "
		" AND slot.wt_warehouse_type = 'Slot' AND slot.disabled = 0) AS slot_count "
		"FROM `tabWarehouse` w "
		"LEFT JOIN `tabWarehouse` pw ON pw.name = w.parent_warehouse "
		"WHERE w.wt_warehouse_type = 'Floor' "
		"AND w.disabled = 0 " + company_filter + "ORDER BY pw.warehouse_name, w.warehouse_name"
	)
	allowed = _permitted_warehouses()
	groups = [r for r in frappe.db.sql(query, params, as_dict=True) if r.id in allowed]
	ws = settings_names([g.id for g in groups])
	for g in groups:
		g["ws"] = ws.get(g.id)  # the WMS Settings it follows: its labels and slot colour
	return groups


TREE_HIDDEN = ("Level", TOTE)  # too many to list; the 3D view shows them inside their slot


@frappe.whitelist()
def get_tree(parent: str | None = None, company: str | None = None):
	"""One level of the warehouse tree for the left pane: the children of `parent`, or the top of the tree (warehouses
	with no parent, or whose parent the user may not see). Disabled warehouses, levels and totes are left out. Each node
	says whether it has children to open and, for a Floor, how many slots it holds."""
	_require_view_permission()
	allowed = _permitted_warehouses()
	w = frappe.qb.DocType("Warehouse")
	q = (
		frappe.qb.from_(w)
		.select(
			w.name.as_("id"), w.warehouse_name.as_("label"), w.parent_warehouse.as_("parent"), w.is_group,
			w.wt_warehouse_type.as_("type"), w.lft, w.rgt, w.company, w.wt_render_mode.as_("render_mode"),
		)
		.where((w.disabled == 0) & (w.wt_warehouse_type.isnull() | w.wt_warehouse_type.notin(TREE_HIDDEN)))
		.orderby(w.lft)
	)  # fmt: skip
	if parent:
		frappe.has_permission("Warehouse", "read", parent, throw=True)
		q = q.where(w.parent_warehouse == parent)
	elif company:
		q = q.where(w.company == company)
	rows = [r for r in q.run(as_dict=True) if r.id in allowed]
	if not parent:  # the top: no parent, or a parent this user cannot see
		rows = [r for r in rows if not r.parent or r.parent not in allowed]
	if not rows:
		return []
	kids = dict(
		frappe.db.sql(
			"""SELECT parent_warehouse, COUNT(*) FROM `tabWarehouse`
			WHERE parent_warehouse IN %(p)s AND disabled = 0 AND IFNULL(wt_warehouse_type, '') NOT IN %(hidden)s
			GROUP BY parent_warehouse""",
			{"p": tuple(r.id for r in rows), "hidden": TREE_HIDDEN},
		)
	)
	slots = {}
	floors = [r for r in rows if r.type == "Floor"]
	if floors:  # slots under each floor, one query
		for f in floors:
			slots[f.id] = 0
		for fid, n in frappe.db.sql(
			"""SELECT f.name, COUNT(s.name) FROM `tabWarehouse` f
			JOIN `tabWarehouse` s ON s.lft > f.lft AND s.rgt < f.rgt AND s.wt_warehouse_type = 'Slot' AND s.disabled = 0
			WHERE f.name IN %(f)s GROUP BY f.name""",
			{"f": tuple(f.id for f in floors)},
		):
			slots[fid] = n
	ws = settings_names([r.id for r in rows])
	return [
		{
			"id": r.id,
			"label": r.label,
			"type": r.type or "",
			"is_group": r.is_group,
			"children": kids.get(r.id, 0),
			"slot_count": slots.get(r.id),
			"render_mode": r.render_mode or "Rack",
			"company": r.company,
			"ws": ws.get(r.id),
		}
		for r in rows
	]


@frappe.whitelist()
def get_path(warehouse: str):
	"""The warehouses from the top of the tree down to `warehouse`'s parent, so the left pane can open them."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	b = _floor_bounds(warehouse)
	allowed = _permitted_warehouses()
	return [
		n
		for n in frappe.get_all(
			"Warehouse", {"lft": ["<", b.lft], "rgt": [">", b.rgt]}, pluck="name", order_by="lft"
		)
		if n in allowed
	]


@frappe.whitelist()
def get_slots(group_warehouse: str):
	"""Return all Slot warehouses under a Floor, with their levels."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", group_warehouse, throw=True)
	return _slots_of(group_warehouse, _permitted_warehouses())


def _slots_of(floor, allowed):
	bounds = _floor_bounds(floor)
	slots = frappe.db.sql(
		"""
		SELECT
			w.name             AS wh,
			w.warehouse_name   AS label,
			w.lft, w.rgt,
			COALESCE(w.wt_row, 0)     AS `row`,
			COALESCE(w.wt_col, 0)     AS col,
			COALESCE(w.wt_row_gap, 0) AS row_gap,
			IF(w.wt_placed, w.wt_pos_x, NULL) AS x, IF(w.wt_placed, w.wt_pos_y, NULL) AS y,
			w.wt_length AS length, w.wt_breadth AS breadth, w.wt_fixture AS fixture
		FROM `tabWarehouse` w
		WHERE w.lft > %(lft)s AND w.rgt < %(rgt)s
		  AND w.wt_warehouse_type = 'Slot'
		  AND w.disabled = 0
		ORDER BY w.wt_row, w.wt_col, w.warehouse_name
	""",
		bounds,
		as_dict=True,
	)
	zones = frappe.db.sql(
		"""
		SELECT w.warehouse_name AS label, w.lft, w.rgt, w.wt_colour AS colour FROM `tabWarehouse` w
		WHERE w.lft > %(lft)s AND w.rgt < %(rgt)s AND w.wt_warehouse_type = 'Zone'
		ORDER BY w.lft
	""",
		bounds,
		as_dict=True,
	)
	for sl in slots:
		# ponytail: slots x zones scan in Python; fine for thousands of each
		around = [z for z in zones if z.lft < sl.lft and z.rgt > sl.rgt]
		sl["zone_path"] = [z.label for z in around]
		sl["colour"] = next((z.colour for z in reversed(around) if z.colour), None)
		del sl["lft"], sl["rgt"]
	slots = [sl for sl in slots if sl["wh"] in allowed]

	levels = _levels_by_slot([sl["wh"] for sl in slots], allowed)
	# WMS Settings > Warehouse Fields to Show, for every slot and level in one query
	details = _details([sl["wh"] for sl in slots] + [lv["wh"] for lvs in levels.values() for lv in lvs])
	ws = settings_names([sl["wh"] for sl in slots])
	for sl in slots:
		sl["ws"] = ws.get(sl["wh"])
		sl["levels"] = levels.get(sl["wh"], [])
		sl["details"] = details.get(sl["wh"], [])
		for lv in sl["levels"]:
			lv["details"] = details.get(lv["wh"], [])

	return slots


# floors' racks sent per call: a big site comes in pages (`start`), the map fills in as they arrive
MAP_FLOORS = 60


@frappe.whitelist()
def get_map(warehouse: str, start: int = 0):
	"""Everything under `warehouse` for the map view: each warehouse with its position (X, Y in metres from its parent's
	corner), size (length, breadth) and rotation, and every Floor's slots with their levels and stock, so the whole
	site is drawn in place. Levels and totes are inside their slots; disabled warehouses are left out.
	The racks come MAP_FLOORS floors at a time: `next` is the `start` of the next page (None on the last), and a later
	page (start > 0) carries only `slots` and `next`."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	allowed = _permitted_warehouses()
	b = _floor_bounds(warehouse)
	nodes = frappe.db.sql(
		"""
		SELECT w.name AS id, w.warehouse_name AS label, w.parent_warehouse AS parent, w.is_group,
			w.wt_warehouse_type AS type, COALESCE(w.wt_render_mode, 'Rack') AS render_mode,
			IF(w.wt_placed, w.wt_pos_x, NULL) AS x, IF(w.wt_placed, w.wt_pos_y, NULL) AS y,
			w.wt_length AS length, w.wt_breadth AS breadth, COALESCE(w.wt_rotation, '0') AS rotation,
			w.wt_floor_no AS floor_no, w.wt_colour AS colour
		FROM `tabWarehouse` w
		WHERE w.lft >= %(lft)s AND w.rgt <= %(rgt)s AND w.disabled = 0
			AND IFNULL(w.wt_warehouse_type, '') NOT IN %(hidden)s
		ORDER BY w.lft
	""",
		{"lft": b.lft, "rgt": b.rgt, "hidden": TREE_HIDDEN},
		as_dict=True,
	)
	nodes = [n for n in nodes if n.id in allowed]
	ids = {n.id for n in nodes}
	floors = [n.id for n in nodes if n.type == "Floor"]
	inside = set()  # what a floor draws itself: its zones and slots are not separate blocks of the map
	for f in floors:
		fb = _floor_bounds(f)
		inside.update(frappe.get_all("Warehouse", {"lft": [">", fb.lft], "rgt": ["<", fb.rgt]}, pluck="name"))
	nodes = [n for n in nodes if n.id not in inside and (n.id == warehouse or n.parent in ids)]
	start = max(int(start or 0), 0)
	end = start + MAP_FLOORS
	page = {
		"slots": {f: _slots_of(f, allowed) for f in floors[start:end]},
		"next": end if end < len(floors) else None,
		"floors": len(floors),
	}
	if start:
		return page
	ws = settings_names([n.id for n in nodes])
	for n in nodes:
		n["ws"] = ws.get(n.id)
	return {"root": warehouse, "nodes": nodes, **page}


@frappe.whitelist(methods=["POST"])
def save_positions(positions: str | list):
	"""Save the map editor's layout: [{warehouse, x, y, length, breadth, rotation}] (metres). Each warehouse is saved
	through the document, so its permissions and Version history apply."""
	_require_edit_permission()
	positions = json.loads(positions) if isinstance(positions, str) else positions
	saved = []
	for p in positions or []:
		doc = _get_doc_for_write(p["warehouse"])
		for key, field in (
			("x", "wt_pos_x"),
			("y", "wt_pos_y"),
			("length", "wt_length"),
			("breadth", "wt_breadth"),
		):
			if key in p:
				value = _flt(p[key])
				if key in ("length", "breadth") and value < 0:
					frappe.throw(_("{0}: {1} cannot be negative.").format(doc.name, key))
				doc.set(field, round(value, 2))
		if "x" in p or "y" in p:
			doc.wt_placed = 1  # from now on the map keeps it where it was put
		if "rotation" in p:
			doc.wt_rotation = "90" if str(p["rotation"]) == "90" else "0"
		doc.save()
		saved.append(doc.name)
	return {"saved": saved}


def stock_by_uom(level_of):
	"""{level: {uom: {qty, reserved}}} for `level_of` ({warehouse holding stock: the level it counts at})."""
	stock = {}
	for r in frappe.db.sql(
		"""
		SELECT b.warehouse, i.stock_uom AS uom, SUM(b.actual_qty) AS qty, SUM(b.reserved_qty) AS reserved
		FROM `tabBin` b
		INNER JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(levels)s AND b.actual_qty != 0
		GROUP BY b.warehouse, i.stock_uom
	""",
		{"levels": tuple(level_of) or ("",)},
		as_dict=True,
	):
		per_uom = stock.setdefault(level_of[r.warehouse], {}).setdefault(r.uom, {"qty": 0.0, "reserved": 0.0})
		per_uom["qty"] += _flt(r.qty)
		per_uom["reserved"] += _flt(r.reserved)
	return stock


def weights(level_of):
	"""{level: {kg, partial}}: the known weight on each level; partial when some stock has no weight set."""
	kg = {}
	for r in frappe.db.sql(
		"""
		SELECT b.warehouse, i.stock_uom, i.weight_per_unit, i.weight_uom, SUM(b.actual_qty) AS qty
		FROM `tabBin` b
		INNER JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(levels)s AND b.actual_qty != 0
		GROUP BY b.warehouse, i.stock_uom, i.weight_per_unit, i.weight_uom
	""",
		{"levels": tuple(level_of) or ("",)},
		as_dict=True,
	):
		w = kg.setdefault(level_of[r.warehouse], {"kg": 0.0, "partial": False})
		factor = kg_per_unit(r.stock_uom, r.weight_per_unit, r.weight_uom)
		if factor is None:
			w["partial"] = True  # some stock has no known weight
		else:
			w["kg"] += _flt(r.qty) * factor
	return kg


def _levels_by_slot(slot_names, allowed):
	"""{slot: [level, ...]} for every level under the given slots, each with per-UOM fill, weight,
	bay type, its totes and its top 20 items (tote contents count at the tote's level).
	Six queries in total, whatever the floor size."""
	if not slot_names:
		return {}
	levels = frappe.db.sql(
		"""
		SELECT w.name AS wh, w.warehouse_name AS label, w.parent_warehouse AS slot,
		       w.wt_bay_type AS bay_type, w.wt_max_weight_kg AS max_kg, w.wt_area AS area,
		       COALESCE(w.wt_weight_limit_action, 'Warn') AS limit_action
		FROM `tabWarehouse` w
		WHERE w.parent_warehouse IN %(slots)s
		  AND w.wt_warehouse_type = 'Level'
		  AND w.disabled = 0
		ORDER BY w.warehouse_name ASC
	""",
		{"slots": tuple(slot_names)},
		as_dict=True,
	)
	levels = [lv for lv in levels if lv.wh in allowed]
	if not levels:
		return {}
	totes = totes_at([lv.wh for lv in levels])
	level_of = {lv.wh: lv.wh for lv in levels} | {t: loc for t, (loc, _id) in totes.items()}
	names = {"levels": tuple(level_of)}

	stock, kg = stock_by_uom(level_of), weights(level_of)
	caps, items, item_count, count_by_wh = {}, {}, {}, {}
	for r in frappe.db.sql(
		"""
		SELECT parent, uom, capacity FROM `tabWarehouse UOM Capacity`
		WHERE parenttype = 'Warehouse' AND parent IN %(levels)s
		ORDER BY idx
	""",
		names,
		as_dict=True,
	):
		caps.setdefault(r.parent, {})[r.uom] = _flt(r.capacity)
	for r in frappe.db.sql(
		"""
		SELECT warehouse, c, n, u, g, a, r, rate, stock_value, total FROM (
			SELECT b.warehouse, b.item_code AS c, i.item_name AS n, i.stock_uom AS u, i.item_group AS g,
			       b.actual_qty AS a, b.reserved_qty AS r, b.valuation_rate AS rate, b.stock_value,
			       ROW_NUMBER() OVER (PARTITION BY b.warehouse ORDER BY b.actual_qty DESC) AS rn,
			       COUNT(*) OVER (PARTITION BY b.warehouse) AS total
			FROM `tabBin` b
			INNER JOIN `tabItem` i ON i.name = b.item_code
			WHERE b.warehouse IN %(levels)s AND b.actual_qty != 0
		) ranked
		WHERE rn <= 20
		ORDER BY warehouse, rn
	""",
		names,
		as_dict=True,
	):
		wh, total = r.pop("warehouse"), r.pop("total")
		r["t"] = totes[wh][1] if wh in totes else None  # tote id, when the stock is in a tote
		items.setdefault(level_of[wh], []).append(r)
		count_by_wh[wh] = total  # every row of a warehouse carries its total
	for wh, total in count_by_wh.items():
		item_count[level_of[wh]] = item_count.get(level_of[wh], 0) + total

	tote_ids = {}
	for loc, tote_id in totes.values():
		tote_ids.setdefault(loc, []).append(tote_id)

	extras = _level_extras([lv.wh for lv in levels])
	shelves = shelf_items([lv.wh for lv in levels])
	by_slot = {}
	for lv in levels:
		level_caps = caps.get(lv.wh, {})
		if shelf := shelves.get(
			lv.wh
		):  # in a shop the stock is on the till's warehouse: show the shelf's share
			_add_shelf(shelf, stock.setdefault(lv.wh, {}), level_caps, items.setdefault(lv.wh, []))
			item_count[lv.wh] = item_count.get(lv.wh, 0) + sum(r.qty > 0 for r in shelf)
			extras.setdefault(lv.wh, {})["shelf"] = {
				"checked": min((str(r.checked_at) for r in shelf if r.checked_at), default=None),
				"unchecked": sum(not r.checked_at for r in shelf),
			}
		uoms = [
			{"u": uom, "qty": b["qty"], "reserved": b["reserved"], "cap": level_caps.get(uom, 0)}
			for uom, b in stock.get(lv.wh, {}).items()
		]
		stocked = {u["u"] for u in uoms}
		uoms += [
			{"u": uom, "qty": 0, "reserved": 0, "cap": cap}
			for uom, cap in level_caps.items()
			if uom not in stocked
		]
		weight = kg.get(lv.wh, {"kg": 0.0, "partial": False})
		by_slot.setdefault(lv.slot, []).append(
			{
				"wh": lv.wh,
				"label": lv.label,
				"uoms": uoms,
				"items": sorted(items.get(lv.wh, []), key=lambda i: -_flt(i["a"]))[:20],
				"item_count": item_count.get(lv.wh, 0),
				"bay_type": lv.bay_type,
				"max_kg": _flt(lv.max_kg),
				"limit_action": lv.limit_action,
				"kg": round(weight["kg"], 3),
				"kg_partial": weight["partial"],
				"area": _flt(lv.area),
				"totes": sorted(tote_ids.get(lv.wh, [])),
				**extras.get(lv.wh, {}),
			}
		)
	return by_slot


def _shelf_rows(shelf):
	return [
		{
			"c": r.item_code,
			"n": r.item_name,
			"u": r.stock_uom,
			"a": r.qty,
			"r": 0,
			"t": None,
			"shelf": 1,  # an estimate, and not to be moved as stock of this warehouse
			"max": flt(r.max_qty),
			"look": frappe.get_cached_value("Item", r.item_code, "wt_look"),
		}
		for r in shelf
	]


def _add_shelf(shelf, stock, caps, items):
	"""Put the shelf rules' estimates into a level's stock, capacity (its maximum, when none is set) and items."""
	full = {}
	for r in shelf:
		stock.setdefault(r.stock_uom, {"qty": 0.0, "reserved": 0.0})["qty"] += r.qty
		full[r.stock_uom] = full.get(r.stock_uom, 0) + flt(r.max_qty)
	for uom, qty in full.items():
		caps[uom] = caps.get(uom) or qty
	items += _shelf_rows(shelf)


SERIALS_PER_FLOOR = 5000  # ponytail: one query per floor; page the serial list if a floor holds more


def _level_extras(levels):
	"""{level: {serials, badges}}: the serial numbers on each level (with WMS Settings > Serial No Fields to Show) and
	the badges other apps add through the `wm_location_badges` hook."""
	if not levels:
		return {}
	sn_fields = _fields_by_warehouse(levels, "serial_no_fields")
	all_fields = sorted({f for fs in sn_fields.values() for f in fs})
	meta = frappe.get_meta("Serial No")
	out = {lv: {"serials": [], "badges": []} for lv in levels}
	if frappe.has_permission("Serial No", "read"):
		for sn in frappe.get_all(
			"Serial No",
			filters={"warehouse": ["in", levels]},
			fields=["name", "item_code", "warehouse", *all_fields],
			order_by="name",
			limit_page_length=SERIALS_PER_FLOOR,
		):
			out[sn.warehouse]["serials"].append(
				{
					"sn": sn.name,
					"item": sn.item_code,
					"fields": [
						{"label": _(meta.get_label(f)), "value": sn.get(f)}
						for f in sn_fields[sn.warehouse]
						if sn.get(f)
					],
				}
			)
	serials = {lv: [s["sn"] for s in extra["serials"]] for lv, extra in out.items()}
	for hook in frappe.get_hooks("wm_location_badges"):
		for lv, badges in (frappe.get_attr(hook)(levels=levels, serials=serials) or {}).items():
			if lv in out:
				out[lv]["badges"] += badges  # [{"label": ..., "color": ...}]
	return out


def _details(warehouses):
	"""{warehouse: [{label, value}]} for WMS Settings > Warehouse Fields to Show; empty values are left out."""
	wh_fields = _fields_by_warehouse(warehouses, "warehouse_fields")
	all_fields = sorted({f for fs in wh_fields.values() for f in fs})
	if not all_fields:
		return {}
	meta = frappe.get_meta("Warehouse")
	return {
		w.name: [
			{"label": _(meta.get_label(f)), "value": w.get(f)}
			for f in wh_fields[w.name]
			if w.get(f) not in (None, "", 0)
		]
		for w in frappe.get_all(
			"Warehouse", filters={"name": ["in", warehouses]}, fields=["name", *all_fields]
		)
	}


def _fields_by_warehouse(warehouses, setting):
	"""{warehouse: the fieldnames listed in `setting` of the WMS Settings it follows}."""
	ws = settings_names(warehouses)
	return {w: fieldnames(settings_for_name(ws.get(w)).get(setting)) for w in warehouses}


def settings_for_name(name):
	return frappe.get_cached_doc("WMS Settings", name) if name else settings_for()


@frappe.whitelist(methods=["POST"])
def save_slot_position(warehouse: str, row: int, col: int, row_gap: float = 0):
	doc = _get_doc_for_write(warehouse)
	doc.update({"wt_row": _int(row), "wt_col": _int(col), "wt_row_gap": _flt(row_gap)})
	doc.save()
	return {"ok": True}


@frappe.whitelist()
def get_floor_layout(group_warehouse: str):
	"""Return the saved Floor Plan editor grid (rows/cells incl. span & aisle flags) for a Floor.

	This is purely editor metadata - it does not drive the 3D scene (which reads
	wt_row/wt_col/wt_row_gap off each Slot warehouse). It exists so aisle markers,
	column spans, and custom row labels survive closing and reopening the editor,
	since aisle cells have no underlying Slot warehouse to store that state on.
	"""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", group_warehouse, throw=True)
	raw = frappe.db.get_value("Warehouse", group_warehouse, "wt_floor_layout")
	if not raw:
		return {}
	try:
		return json.loads(raw)
	except Exception:
		return {}


@frappe.whitelist(methods=["POST"])
def save_floor_layout(group_warehouse: str, layout: str | dict | list):
	"""Persist the Floor Plan editor grid as JSON on the Floor warehouse."""
	doc = _get_doc_for_write(group_warehouse)
	doc.wt_floor_layout = layout if isinstance(layout, str) else json.dumps(layout)
	doc.save()
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def save_uom_capacity(warehouse: str, uom: str, capacity: float):
	doc = _get_doc_for_write(warehouse)
	row = next((r for r in doc.get("wt_uom_capacities") or [] if r.uom == uom), None)
	if row:
		row.capacity = _flt(capacity)
	else:
		doc.append("wt_uom_capacities", {"uom": uom, "capacity": _flt(capacity)})
	doc.save()
	return {"ok": True}


@frappe.whitelist()
def check_app_permission():
	"""Used by Frappe to decide whether to show the app icon on /apps screen."""
	return can_view()


@frappe.whitelist()
def get_user_access():
	"""Returns the current user's access level for the frontend to adapt UI."""
	from warehouse_management.api.move import can_move

	return {
		"can_view": can_view(),
		"can_edit": can_edit(),
		"can_move": can_move(),
		"can_report": bool(frappe.has_permission("Warehouse Problem", "create")),
		"can_book": bool(frappe.has_permission("Level Booking", "create")),
		# every WMS Settings by name; each group, slot and warehouse row says which one it follows ("ws")
		"profiles": {
			name: _profile(frappe.get_cached_doc("WMS Settings", name))
			for name in frappe.get_all("WMS Settings", pluck="name")
		},
		"default": settings_for().name,
	}


# the lists the map can open: {name: its checkbox in WMS Settings}
PANELS = {
	"route": "enable_walking_route",
	"quarantine": "enable_quarantine",
	"danger": "enable_danger_check",
	"replay": "enable_replay",
	"fit": "enable_fit_check",
	"docks": "enable_dock_appointments",
	"gaps": "enable_shelf_gaps",
	"sizes": "enable_size_grid",
	"losses": "enable_loss_watch",
	"story": "enable_item_history",
}
# the reports the map links to: {name: its checkbox in WMS Settings}
REPORTS = {
	"Cost of Space": "enable_space_cost",
	"Space to Rent": "enable_space_rent",
	"When Will We Be Full": "enable_forecast",
	"Slotting Suggestions": "enable_slotting",
}


def _profile(settings):
	from warehouse_management.api.insights import can_see_value, views_for

	shelves = cint(settings.get("enable_shelf_stock"))
	return {
		"shop": cint(settings.get("enable_shop_look"))
		and {
			"fixture": frappe.get_cached_value("Place Type", settings.store_type, "default_fixture")
			if settings.store_type
			else None,
			"colour": settings.shop_colour or "#2563eb",
			"logo": settings.shop_logo,
		},
		"stacked": cint(settings.get("enable_stacked_floors")) and {"first": cint(settings.stacked_first)},
		"live": shelves and cint(settings.get("enable_live_sales")),
		"labels": _labels(settings),
		"bay_fill": settings.bay_fill or "Fullest Level",
		"views": views_for(settings),  # Colour by: only what is enabled and this user may see
		"view_default": settings.get("color_by_default") or "Fill",
		"health": cint(settings.get("enable_health_check")),
		"moves": cint(settings.get("enable_map_moves")),
		"problems": cint(settings.get("enable_problem_pins")),
		"owners": cint(settings.get("enable_zone_owners")),
		"wall": cint(settings.get("enable_wall_screen")),
		"bins": cint(settings.get("enable_bin_view"))
		and {"shows": settings.bin_view_shows or "Item Code", "first": cint(settings.bin_view_first)},
		"spots": cint(settings.get("enable_best_spot")),
		"bookings": cint(settings.get("enable_bookings")),
		"tidy": cint(settings.get("enable_tidy_up")),
		"panels": [
			panel
			for panel, flag in PANELS.items()
			if cint(settings.get(flag)) and (shelves or panel not in ("gaps", "sizes", "losses"))
		],
		"replay_days": cint(settings.get("replay_days")) or 90,
		"plans": cint(settings.get("enable_floor_plan")),
		"trial": cint(settings.get("enable_layout_trial"))
		and bool(frappe.has_permission("Layout Trial", "create")),
		"bank": cint(settings.get("enable_bank_report")) and can_see_value(settings),
		"reports": [name for name, flag in REPORTS.items() if cint(settings.get(flag))],
	}


def role_labels(warehouse=None):
	"""{role: the name to show for it} in the WMS Settings `warehouse` follows (Location Labels); a blank label shows
	the role itself."""
	return _labels(settings_for(warehouse))


def _labels(settings):
	return {role: (settings.get(f"label_{role.lower()}") or "").strip() or role for role in ROLES}


# ─────────────────────────────────────────────────────────────
# WAREHOUSE CRUD  (Manage Warehouses panel)
# ─────────────────────────────────────────────────────────────


def _default_is_group(wt_warehouse_type):
	"""Building/Floor/Zone/Slot are containers by convention; Level is the leaf stock warehouse."""
	return 0 if wt_warehouse_type == "Level" else 1


def _set_uom_capacities(doc, rows):
	doc.set("wt_uom_capacities", [])
	for row in rows or []:
		if row.get("uom"):
			doc.append("wt_uom_capacities", {"uom": row.get("uom"), "capacity": _flt(row.get("capacity"))})


def _set_extra_fields(doc, data):
	for field in EXTRA_FIELDS:
		if field in data and field != "wt_placed":
			doc.set(field, data.get(field) or None)
	if (
		"wt_pos_x" in data or "wt_pos_y" in data
	):  # a position typed on the form places it on the map; both blank: auto
		doc.wt_placed = int(any(data.get(f) not in (None, "") for f in ("wt_pos_x", "wt_pos_y")))


@frappe.whitelist()
def get_uom_list():
	"""UOM options for the WT UOM Capacities table in the warehouse form."""
	_require_view_permission()
	return frappe.get_all("UOM", fields=["name"], order_by="name asc", pluck="name")


@frappe.whitelist()
def get_parent_warehouse_options(wt_warehouse_type: str, company: str | None = None):
	"""Valid parents for a given Warehouse Type (3D): one theatre level up.
	Building's valid parent is the company's root warehouse (e.g. 'All Warehouses - ABBR')."""
	_require_view_permission()

	parent_roles = {
		"Floor": ["Building"],
		"Zone": ["Floor", "Zone"],
		"Slot": ["Floor", "Zone"],
		"Level": ["Slot"],
	}.get(wt_warehouse_type)
	if parent_roles:
		filters = {"wt_warehouse_type": ["in", parent_roles], "disabled": 0}
	elif wt_warehouse_type == "Building":
		filters = {"is_group": 1, "parent_warehouse": ["in", ["", None]]}
	else:
		return []

	if company:
		filters["company"] = company
	return frappe.get_list(
		"Warehouse", filters=filters, fields=["name", "warehouse_name"], order_by="warehouse_name asc"
	)


@frappe.whitelist()
def get_warehouse_manage_list(company: str | None = None):
	"""Full warehouse list (all theatre roles, incl. disabled) for the Manage Warehouses panel."""
	_require_edit_permission()
	filters = {"company": company} if company else {}
	rows = frappe.get_list(
		"Warehouse",
		filters=filters,
		fields=[
			"name",
			"warehouse_name",
			"wt_warehouse_type",
			"parent_warehouse",
			"is_group",
			"disabled",
			"company",
		],
		order_by="disabled asc, wt_warehouse_type asc, warehouse_name asc",
		limit_page_length=0,
	)
	ws = settings_names([r.name for r in rows])
	for r in rows:
		r["ws"] = ws.get(r.name)
	return rows


@frappe.whitelist()
def get_warehouse_detail(warehouse: str):
	"""Full field set for the edit form, incl. the WT UOM Capacities child table."""
	_require_edit_permission()
	doc = frappe.get_doc("Warehouse", warehouse)
	doc.check_permission("read")
	return {
		"name": doc.name,
		"warehouse_name": doc.warehouse_name,
		"company": doc.company,
		"wt_warehouse_type": doc.get("wt_warehouse_type"),
		"parent_warehouse": doc.parent_warehouse,
		"is_group": doc.is_group,
		"disabled": doc.disabled,
		"wt_row": doc.get("wt_row") or 0,
		"wt_col": doc.get("wt_col") or 0,
		"wt_row_gap": doc.get("wt_row_gap") or 0,
		"uom_capacities": [
			{"uom": r.uom, "capacity": r.capacity} for r in (doc.get("wt_uom_capacities") or [])
		],
		**{field: doc.get(field) for field in EXTRA_FIELDS},
		"wt_area": doc.get("wt_area"),
		"ws": settings_names([doc.name]).get(doc.name),
	}


@frappe.whitelist(methods=["POST"])
def create_warehouse(data: str | dict):
	_require_edit_permission()
	if isinstance(data, str):
		data = json.loads(data)

	warehouse_name = (data.get("warehouse_name") or "").strip()
	if not warehouse_name:
		frappe.throw(_("Warehouse Name is required."))

	wt_type = data.get("wt_warehouse_type")
	if wt_type not in ROLES:
		frappe.throw(_("A valid Warehouse Type (3D) is required."))

	is_group = data.get("is_group")
	is_group = _int(is_group) if is_group is not None else _default_is_group(wt_type)

	doc = frappe.new_doc("Warehouse")
	doc.warehouse_name = warehouse_name
	doc.company = data.get("company")
	doc.wt_warehouse_type = wt_type
	doc.parent_warehouse = data.get("parent_warehouse") or None
	doc.is_group = is_group
	doc.wt_row = _int(data.get("wt_row"))
	doc.wt_col = _int(data.get("wt_col"))
	doc.wt_row_gap = _flt(data.get("wt_row_gap"))
	_set_uom_capacities(doc, data.get("uom_capacities"))
	_set_extra_fields(doc, data)

	doc.insert()  # enforces Warehouse "create" permission
	return {"ok": True, "name": doc.name}


@frappe.whitelist(methods=["POST"])
def update_warehouse(warehouse: str, data: str | dict):
	if isinstance(data, str):
		data = json.loads(data)

	doc = _get_doc_for_write(warehouse)

	if (data.get("warehouse_name") or "").strip():
		doc.warehouse_name = data["warehouse_name"].strip()
	if data.get("wt_warehouse_type") in ROLES:
		doc.wt_warehouse_type = data["wt_warehouse_type"]
	if "parent_warehouse" in data:
		doc.parent_warehouse = data.get("parent_warehouse") or None
	if "is_group" in data and data.get("is_group") is not None:
		doc.is_group = _int(data.get("is_group"))
	if "company" in data and data.get("company"):
		doc.company = data.get("company")

	# Only touch layout/capacity fields the caller actually sent: a rename-only payload
	# (Config modal) must not reset the slot to row 0/col 0 or wipe its capacities.
	if "wt_row" in data:
		doc.wt_row = _int(data.get("wt_row"))
	if "wt_col" in data:
		doc.wt_col = _int(data.get("wt_col"))
	if "wt_row_gap" in data:
		doc.wt_row_gap = _flt(data.get("wt_row_gap"))
	if "uom_capacities" in data:
		_set_uom_capacities(doc, data.get("uom_capacities"))
	_set_extra_fields(doc, data)

	doc.save()
	return {"ok": True, "name": doc.name}


def _has_open_quantities(warehouse):
	return bool(
		frappe.get_all(
			"Bin",
			filters={"warehouse": warehouse},
			or_filters=[
				["actual_qty", "!=", 0],
				["reserved_qty", "!=", 0],
				["ordered_qty", "!=", 0],
				["indented_qty", "!=", 0],
				["planned_qty", "!=", 0],
			],
			limit=1,
		)
	)


@frappe.whitelist(methods=["POST"])
def delete_warehouse(warehouse: str):
	"""Hard-delete when the warehouse has no stock history; disable it when it has history but no
	open quantities. Never disables a warehouse that still holds or expects stock, because ERPNext
	rejects every posting to a disabled warehouse and that stock would be stranded."""
	doc = _get_doc_for_write(warehouse)

	if frappe.db.exists("Warehouse", {"parent_warehouse": warehouse}):
		frappe.throw(_("This warehouse has child warehouses. Delete or reassign them first."))

	if _has_open_quantities(warehouse):
		frappe.throw(
			_(
				"Warehouse {0} still holds or expects stock (actual, reserved, ordered, requested or planned quantity). "
				"Move the stock and close open orders before removing it."
			).format(warehouse)
		)

	if not doc.check_if_sle_exists():
		frappe.delete_doc("Warehouse", warehouse)  # enforces Warehouse "delete" permission
		return {"ok": True, "disabled": False, "message": _("Warehouse deleted.")}

	doc.disabled = 1
	doc.save()
	return {
		"ok": True,
		"disabled": True,
		"message": _(
			"This warehouse has transaction history, so it was disabled instead of permanently deleted."
		),
	}


@frappe.whitelist(methods=["POST"])
def split_area(
	warehouse: str,
	new_name: str,
	length: float = 0,
	breadth: float = 0,
	max_weight_kg: float = 0,
	keep: str | dict | None = None,
	moves: str | list | None = None,
):
	"""Carve a new area (Level) out of `warehouse`, e.g. an overflow pile beside a full one.

	The new area gets the same parent, bay type and limit action, its own size and weight limit, and
	`wt_split_from` = the original. keep: {length, breadth, max_weight_kg} for what remains of the original.
	moves: [{item_code, qty, batch_no?}] stock to carry over, posted as one Material Transfer."""
	source = _get_doc_for_write(warehouse)
	if source.get("wt_warehouse_type") != "Level" or source.is_group:
		frappe.throw(_("Only a storage Level can be split."))
	keep = json.loads(keep) if isinstance(keep, str) else (keep or {})
	moves = json.loads(moves) if isinstance(moves, str) else (moves or [])

	area = frappe.new_doc("Warehouse")
	area.update(
		{
			"warehouse_name": (new_name or "").strip(),
			"company": source.company,
			"parent_warehouse": source.parent_warehouse,
			"is_group": 0,
			"wt_warehouse_type": "Level",
			"wt_bay_type": source.get("wt_bay_type"),
			"wt_weight_limit_action": source.get("wt_weight_limit_action"),
			"wt_length": _flt(length),
			"wt_breadth": _flt(breadth),
			"wt_max_weight_kg": _flt(max_weight_kg),
			"wt_split_from": source.name,
		}
	)
	area.insert()  # Warehouse create permission

	if keep:
		for key, field in (
			("length", "wt_length"),
			("breadth", "wt_breadth"),
			("max_weight_kg", "wt_max_weight_kg"),
		):
			if key in keep:
				source.set(field, _flt(keep[key]))
		source.save()

	moves = [m for m in moves if _flt(m.get("qty")) > 0]
	entry = None
	if moves:
		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Transfer",
				"company": source.company,
				"remarks": _("Split of {0} into {1}").format(source.name, area.name),
				"items": [
					{
						"item_code": m["item_code"],
						"qty": _flt(m["qty"]),
						"s_warehouse": source.name,
						"t_warehouse": area.name,
						**(
							{"use_serial_batch_fields": 1, "batch_no": m["batch_no"]}
							if m.get("batch_no")
							else {}
						),
					}
					for m in moves
				],
			}
		)
		entry.insert()
		entry.submit()
	return {"name": area.name, "stock_entry": entry.name if entry else None}


_PATTERN = re.compile(r"(?:[^{}]|\{bay\}|\{(?:tier|row)(?::0?\d*d)?\})*")
GENERATE_NOW_LIMIT = 300  # more levels than this are created by a background job


def _expand_bays(bays):
	"""'A-D,F' -> [A, B, C, D, F]; '1-3' -> [1, 2, 3]; anything else is taken literally."""
	out = []
	for token in (t.strip() for t in (bays or "").split(",")):
		first, _, last = token.partition("-")
		if last and len(first) == len(last) == 1 and first.isalpha() and last.isalpha():
			out += [chr(c) for c in range(ord(first.upper()), ord(last.upper()) + 1)]
		elif last and first.isdigit() and last.isdigit():
			out += [str(n) for n in range(int(first), int(last) + 1)]
		elif token:
			out.append(token)
	return out


def _location_plan(bays, tiers, rows, level_pattern, slot_pattern):
	for pattern in (level_pattern, slot_pattern):
		if not _PATTERN.fullmatch(pattern or ""):
			frappe.throw(
				_("Naming pattern {0} may use only {{bay}}, {{tier}} and {{row}} (e.g. {{row:02d}}).").format(
					frappe.bold(pattern)
				)
			)
	if tiers < 1 or rows < 1:
		frappe.throw(_("Tiers and rows must be at least 1."))
	bays = _expand_bays(bays)
	if not bays:
		frappe.throw(_("Give at least one bay, e.g. A-D."))
	total = len(bays) * rows * tiers
	if total > 10000:
		frappe.throw(_("{0} levels is too many for one run; generate the layout in parts.").format(total))
	return [
		(
			bay_index,
			row,
			slot_pattern.format(bay=bay, row=row, tier=0),
			[level_pattern.format(bay=bay, tier=tier, row=row) for tier in range(1, tiers + 1)],
		)
		for bay_index, bay in enumerate(bays)
		for row in range(1, rows + 1)
	]


@frappe.whitelist(methods=["POST"])
def generate_locations(
	parent: str,
	bays: str,
	tiers: int,
	rows: int,
	level_pattern: str = "{bay}{tier}{row:02d}",
	slot_pattern: str = "{bay}-{row:02d}",
	uom: str | None = None,
	capacity: float = 0,
	preview: int = 0,
):
	"""Build a rack layout under a Floor or Zone: one Slot per bay and row, one Level per tier, named by
	pattern (default: A120 = bay A, tier 1, row 20). Existing names are skipped, so it can be re-run to
	extend a layout. Levels stack by name in 3D, so tier 1 sits at the bottom."""
	_require_edit_permission()
	floor = frappe.get_doc("Warehouse", parent)
	floor.check_permission("read")
	if floor.get("wt_warehouse_type") not in ("Floor", "Zone") or not floor.is_group:
		frappe.throw(_("Generate locations under a Floor or Zone."))
	tiers = cint(tiers)
	plan = _location_plan(bays, tiers, cint(rows), level_pattern, slot_pattern)
	total = len(plan) * tiers

	existing = set(
		frappe.get_all(
			"Warehouse", filters={"company": floor.company}, pluck="warehouse_name", limit_page_length=0
		)
	)
	new_levels = sum(1 for *_x, levels in plan for name in levels if name not in existing)
	if cint(preview):
		return {
			"slots": len(plan),
			"levels": total,
			"new_levels": new_levels,
			"sample": plan[0][3][:3] + plan[-1][3][-1:],
		}
	return _build_locations(floor.name, floor.company, plan, new_levels, uom, capacity)


def _build_locations(parent, company, plan, new_levels, uom=None, capacity=0):
	"""Create the planned locations, in the background when there are many."""
	args = dict(parent=parent, company=company, plan=plan, uom=uom, capacity=_flt(capacity))
	if new_levels > GENERATE_NOW_LIMIT:
		# after commit: the parent may be new in this very request
		frappe.enqueue(_create_locations, queue="long", timeout=3600, enqueue_after_commit=True, **args)
		return {"queued": True, "new_levels": new_levels}
	return _create_locations(**args)


def _create_locations(parent, company, plan, uom=None, capacity=0):
	existing = {
		w.warehouse_name: w.name
		for w in frappe.get_all(
			"Warehouse", filters={"company": company}, fields=["name", "warehouse_name"], limit_page_length=0
		)
	}
	created = {"slots": 0, "levels": 0, "skipped": 0}
	for bay_index, row, slot_name, levels in plan:
		slot = existing.get(slot_name)
		if not slot:
			slot = (
				frappe.get_doc(
					doctype="Warehouse",
					warehouse_name=slot_name,
					company=company,
					parent_warehouse=parent,
					is_group=1,
					wt_warehouse_type="Slot",
					wt_row=bay_index,
					wt_col=row - 1,
				)
				.insert()  # Warehouse create permission
				.name
			)
			created["slots"] += 1
		for name in levels:
			if name in existing:
				created["skipped"] += 1
				continue
			level = frappe.get_doc(
				doctype="Warehouse",
				warehouse_name=name,
				company=company,
				parent_warehouse=slot,
				is_group=0,
				wt_warehouse_type="Level",
			)
			if uom and capacity:
				level.append("wt_uom_capacities", {"uom": uom, "capacity": capacity})
			level.insert()
			created["levels"] += 1
	return created


# ─────────────────────────────────────────────────────────────
# SEARCH, ITEMS, PUTAWAY RULES, BAY SUGGESTION
# ─────────────────────────────────────────────────────────────


def _locate(warehouses):
	"""{warehouse: {floor, floor_name, slot, slot_label, zone_path}} from the Warehouse tree (one query)."""
	if not warehouses:
		return {}
	out = {
		wh: {"floor": None, "floor_name": None, "slot": None, "slot_label": None, "zone_path": []}
		for wh in warehouses
	}
	for r in frappe.db.sql(
		"""
		SELECT h.name AS wh, a.name, a.warehouse_name, a.wt_warehouse_type AS role
		FROM `tabWarehouse` h
		JOIN `tabWarehouse` a ON a.lft <= h.lft AND a.rgt >= h.rgt
		WHERE h.name IN %(whs)s AND a.wt_warehouse_type IN ('Floor', 'Zone', 'Slot')
		ORDER BY a.lft
	""",
		{"whs": tuple(warehouses)},
		as_dict=True,
	):
		loc = out[r.wh]
		if r.role == "Floor":
			loc.update(floor=r.name, floor_name=r.warehouse_name)
		elif r.role == "Slot":
			loc.update(slot=r.name, slot_label=r.warehouse_name)
		else:
			loc["zone_path"].append(r.warehouse_name)
	return out


MOST_ITEMS = 50  # in one search


def _exact_first(doctype, q, limit, exact=(), filters=None, fields=("name",), order_by=None):
	"""The names the user may see: the one that was typed always, then those that only contain it."""
	first = frappe.get_list(doctype, {**(filters or {}), "name": ["in", [q, *exact]]}, pluck="name")
	rest = frappe.get_list(
		doctype,
		{**(filters or {}), "name": ["not in", first or [""]]},
		or_filters={f: ["like", f"%{q}%"] for f in fields},
		pluck="name",
		order_by=order_by,
		limit_page_length=limit + 1,
	)
	found = first + rest
	return found[:limit], len(found) > limit


@frappe.whitelist()
def find_locations(query: str):
	"""Where is it? Serial No, Batch or Item (code, barcode or name), across every floor the user may see."""
	return _find(query)[0]


def _find(query):
	"""(the hits, the items that match, whether more of them do). An item's hits add up to its stock in ERPNext."""
	_require_view_permission()
	q = (query or "").strip()
	if len(q) < 2:
		return [], [], False
	like = f"%{q}%"
	hits = []
	allowed = _permitted_warehouses()

	if frappe.has_permission("Serial No", "read"):
		names, _more = _exact_first("Serial No", q, 20, filters={"warehouse": ["is", "set"]})
		for sn in frappe.get_all(
			"Serial No",
			{"name": ["in", names or [""]], "warehouse": ["is", "set"]},
			["name", "item_code", "warehouse"],
		):
			hits.append(
				{
					"kind": "Serial No",
					"ref": sn.name,
					"item": sn.item_code,
					"warehouse": sn.warehouse,
					"qty": 1,
				}
			)

	if frappe.has_permission("Batch", "read"):
		from erpnext.stock.doctype.batch.batch import get_batch_qty

		names, _more = _exact_first("Batch", q, 10)
		for batch in frappe.get_all("Batch", {"name": ["in", names or [""]]}, ["name", "item"]):
			for row in get_batch_qty(batch_no=batch.name) or []:
				if flt(row.get("qty")) > 0:
					hits.append(
						{
							"kind": "Batch",
							"ref": batch.name,
							"item": batch.item,
							"warehouse": row.get("warehouse"),
							"qty": flt(row.get("qty")),
						}
					)

	items, more = _exact_first(
		"Item",
		q,
		MOST_ITEMS,
		exact=frappe.get_all("Item Barcode", {"barcode": q}, pluck="parent"),
		filters={"has_variants": 0},
		fields=("name", "item_name"),
		order_by="item_name, name",
	)
	stock = {}
	if items:
		for b in frappe.get_list(
			"Bin",
			filters={"item_code": ["in", items], "actual_qty": ["!=", 0]},
			fields=["item_code", "warehouse", "actual_qty"],
			limit_page_length=0,
		):
			stock[b.item_code, b.warehouse] = flt(b.actual_qty)
	hits += [
		{
			"kind": "Item",
			"ref": item,
			"item": item,
			"warehouse": wh,
			"qty": qty,
			"part": part,
			"note": _part_text(part),
		}
		for item, wh, qty, part in _places_of(items, stock, allowed)
	]

	if frappe.has_permission("Storage Bin", "read"):
		for tote in frappe.get_list(
			"Storage Bin",
			filters={"name": ["like", like], "location": ["is", "set"]},
			fields=["name", "warehouse"],
			limit_page_length=10,
		):
			hits.append(
				{"kind": "Storage Bin", "ref": tote.name, "item": None, "warehouse": tote.warehouse, "qty": 1}
			)

	locations = frappe.get_list(
		"Warehouse",
		or_filters={"name": ["like", like], "warehouse_name": ["like", like]},
		filters={"disabled": 0, "wt_warehouse_type": ["is", "set"]},
		fields=["name", "wt_warehouse_type"],
		limit_page_length=10,
	)
	for wh in sorted(locations, key=lambda w: len(w.name)):  # the closest match (the shortest name) first
		hits.append({"kind": "Location", "ref": wh.name, "item": None, "warehouse": wh.name, "qty": None})
	# other apps add their own keys (a vehicle's registration, a location label...): hook wm_location_search(query)
	for hook in frappe.get_hooks("wm_location_search"):
		hits += frappe.get_attr(hook)(query=q) or []

	hits = [h for h in hits if h.get("warehouse") in allowed]
	tote_of = {
		t.warehouse: t
		for t in frappe.get_all(
			"Storage Bin",
			filters={"warehouse": ["in", list({h["warehouse"] for h in hits}) or [""]]},
			fields=["name", "warehouse", "location"],
		)
	}
	for h in hits:
		tote = tote_of.get(h["warehouse"])
		h["tote"] = tote.name if tote else None
		if tote and tote.location:
			h["warehouse"] = tote.location  # the level the tote sits on
	where = _locate(list({h["warehouse"] for h in hits}))
	for h in hits:
		h.update(where.get(h["warehouse"], {}))
	return hits, items, more


def _part_text(part):
	return {
		"loose": _("In the shop, but on no planned shelf"),
		"sold": _("Sold at a till, not booked in ERPNext yet"),
		"missing": _("Missing since a shelf check"),
		"over": _("More on the shelves than in ERPNext: count them"),
		"rejected": _("Rejected"),
	}.get(part)


def _places_of(items, stock, allowed):
	"""[(item, warehouse, qty, part)] of `stock`, {(item, warehouse): qty}. In a shop the till's warehouse is split up:
	what is on each shelf, and the rest, where `part` says what it is. The parts always add up to the whole."""
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import get_pos_reserved_qty_map

	from warehouse_management.api.losses import still_missing

	shelves = [r for r in work_out(items) if r.warehouse in allowed and r.place in allowed] if items else []
	tills = {(r.item_code, r.place) for r in shelves}
	left, out = dict(stock), []
	for r in shelves:
		if r.qty > 0:
			out.append((r.item_code, r.warehouse, r.qty, None))
			left[r.item_code, r.place] = flt(left.get((r.item_code, r.place), 0) - r.qty, 6)
	if not left:
		return out
	places = {wh for _item, wh in left}
	gone = {"sold": get_pos_reserved_qty_map(set(items), places), "missing": still_missing(items)}
	rejected = frappe.get_all(
		"Warehouse", {"name": ["in", list(places)], "is_rejected_warehouse": 1}, pluck="name"
	)
	for key, qty in left.items():
		for part, of in gone.items():
			some = min(flt(of.get(key)), qty)
			if some > 0:
				out.append((*key, some, part))
				qty = flt(qty - some, 6)
		if qty:
			part = "rejected" if key[1] in rejected else None
			if key in tills:
				part = "loose" if qty > 0 else "over"
			out.append((*key, qty, part))
	return out


@frappe.whitelist()
def search(query: str):
	"""The search box of the map: each item with its total, what is still free, and every place it is in; then the serial
	nos, batches, totes and locations."""
	from warehouse_management.api.refill import _open_picks

	hits, items, more = _find(query)
	info = {
		i.name: i
		for i in frappe.get_all("Item", {"name": ["in", items or [""]]}, ["name", "item_name", "stock_uom"])
	}
	promised = {}
	if items:
		allowed = _permitted_warehouses()
		planned = {}
		for (item, wh, _batch), (_taken, qty) in _open_picks(items).items():
			planned[item, wh] = planned.get((item, wh), 0) + qty
		for b in frappe.get_list(
			"Bin",
			{"item_code": ["in", items]},
			["item_code", "warehouse", "reserved_qty", "reserved_stock"],
			limit_page_length=0,
		):
			if b.warehouse in allowed:  # a pick for an order shows in both, so the larger one counts
				qty = max(
					flt(b.reserved_qty), flt(b.reserved_stock), planned.get((b.item_code, b.warehouse), 0)
				)
				promised[b.item_code] = promised.get(b.item_code, 0) + qty
		for h in frappe.get_all(
			"Stock Hold",
			{"item_code": ["in", items], "status": "Active", "expires_at": [">", now_datetime()]},
			["item_code", "warehouse", "qty"],
		):
			if h.warehouse in allowed:
				promised[h.item_code] = promised.get(h.item_code, 0) + flt(h.qty)
	found = {
		i: {"code": i, "name": info[i].item_name, "uom": info[i].stock_uom, "total": 0, "places": []}
		for i in items
	}
	others = []
	for h in hits:
		if h["kind"] == "Item" and "part" in h:  # not one that another app found
			found[h["item"]]["places"].append(h)
		else:
			others.append(h)
	for code, f in found.items():
		f["total"] = flt(sum(p["qty"] for p in f["places"]), 6)
		gone = sum(p["qty"] for p in f["places"] if p["part"] in ("sold", "missing", "rejected"))
		f["free"] = flt(max(f["total"] - gone - promised.get(code, 0), 0), 6)
		f["places"].sort(key=lambda p: (bool(p["part"]), -p["qty"]))
	# a serial no or batch that has left the building still has its story
	for kind, field in (("Serial No", "item_code"), ("Batch", "item")):
		ref = frappe.db.get_value(kind, query.strip(), ["name", f"{field} as item"], as_dict=True)
		if (
			ref
			and not any(h.get("ref") == ref.name for h in others)
			and frappe.has_permission(kind, "read", ref.name)
		):
			others.insert(0, {"kind": kind, "ref": ref.name, "item": ref.item, "warehouse": None, "qty": 0})
	return {"items": list(found.values()), "others": others, "more": more}


@frappe.whitelist()
def get_level_items(warehouse: str):
	"""Every item in one level, including its totes (the floor payload carries only the top 20)."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	totes = totes_at([warehouse])
	rows = frappe.db.sql(
		"""
		SELECT b.warehouse, b.item_code AS c, i.item_name AS n, i.stock_uom AS u, i.item_group AS g,
		       b.actual_qty AS a, b.reserved_qty AS r, b.valuation_rate AS rate, b.stock_value
		FROM `tabBin` b
		INNER JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(whs)s AND b.actual_qty != 0
		ORDER BY b.actual_qty DESC
		LIMIT 2000
	""",
		{"whs": (warehouse, *totes)},
		as_dict=True,
	)
	for r in rows:
		wh = r.pop("warehouse")
		r["t"] = totes[wh][1] if wh in totes else None
	return rows + _shelf_rows(shelf_items([warehouse]).get(warehouse, []))


def _levels_under(warehouse):
	"""Levels at or under `warehouse`, in floor order (slot row, col, level name)."""
	bounds = _floor_bounds(warehouse)
	return frappe.db.sql(
		"""
		SELECT lv.name, lv.warehouse_name AS label, lv.company, lv.parent_warehouse AS slot,
		       lv.wt_bay_type AS bay_type, lv.wt_max_weight_kg AS max_kg
		FROM `tabWarehouse` lv
		LEFT JOIN `tabWarehouse` sl ON sl.name = lv.parent_warehouse
		WHERE lv.lft >= %(lft)s AND lv.rgt <= %(rgt)s
		  AND lv.wt_warehouse_type = 'Level' AND lv.disabled = 0 AND lv.is_group = 0
		ORDER BY sl.wt_row, sl.wt_col, sl.warehouse_name, lv.warehouse_name
	""",
		bounds,
		as_dict=True,
	)


def _capacities(levels):
	caps = {}
	for r in frappe.get_all(
		"Warehouse UOM Capacity",
		filters={"parenttype": "Warehouse", "parent": ["in", levels]},
		fields=["parent", "uom", "capacity"],
	):
		caps.setdefault(r.parent, {})[r.uom] = flt(r.capacity)
	return caps


@frappe.whitelist(methods=["POST"])
def sync_putaway_rules(warehouse: str, items: str | list | None = None):
	"""Create or update ERPNext Putaway Rules from the WT UOM capacities of every level at or under
	`warehouse`, so the capacity drawn in 3D is the one ERPNext uses to place stock.

	items: JSON list of item codes; default = items currently stocked in those levels.
	A level is used for an item only if it has a capacity in the item's stock UOM and a compatible bay type.
	"""
	_require_edit_permission()
	frappe.has_permission("Putaway Rule", "create", throw=True)
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	levels = _levels_under(warehouse)
	names = [lv.name for lv in levels]
	if not names:
		return {"created": 0, "updated": 0, "skipped": []}
	caps = _capacities(names)

	if isinstance(items, str):
		items = json.loads(items)
	if not items:
		items = frappe.get_all(
			"Bin",
			filters={"warehouse": ["in", names], "actual_qty": [">", 0]},
			pluck="item_code",
			distinct=True,
		)
	item_info = {
		i.name: i
		for i in frappe.get_all(
			"Item", filters={"name": ["in", items]}, fields=["name", "stock_uom", "wt_bay_type"]
		)
	}

	from erpnext.stock.utils import get_stock_balance

	created, updated, skipped = 0, 0, []
	for item_code in items:
		info = item_info.get(item_code)
		if not info:
			skipped.append({"item": item_code, "reason": _("Item not found")})
			continue
		for priority, lv in enumerate(levels, start=1):
			capacity = caps.get(lv.name, {}).get(info.stock_uom)
			if not capacity:
				continue
			if info.wt_bay_type and lv.bay_type and info.wt_bay_type != lv.bay_type:
				continue
			if capacity < flt(get_stock_balance(item_code, lv.name)):
				skipped.append(
					{"item": item_code, "warehouse": lv.name, "reason": _("capacity is below current stock")}
				)
				continue
			existing = frappe.db.exists("Putaway Rule", {"item_code": item_code, "warehouse": lv.name})
			rule = frappe.get_doc("Putaway Rule", existing) if existing else frappe.new_doc("Putaway Rule")
			rule.update(
				{
					"item_code": item_code,
					"warehouse": lv.name,
					"company": lv.company,
					"capacity": capacity,
					"uom": info.stock_uom,
					"stock_uom": info.stock_uom,
					"conversion_factor": 1,
					# ERPNext checks stock_capacity before computing it (the form sets it client-side)
					"stock_capacity": capacity,
					"priority": priority,
				}
			)
			rule.save()  # enforces Putaway Rule permissions and ERPNext's own validations
			if existing:
				updated += 1
			else:
				created += 1
	return {"created": created, "updated": updated, "skipped": skipped}


@frappe.whitelist()
def suggest_free_bay(floor: str, item_code: str | None = None, qty: float = 1):
	"""First level on the floor (row, column, level order) that can take `qty` of the item:
	room in its UOM capacity (or empty when it has none), a compatible bay type, and within its weight limit."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", floor, throw=True)
	qty = flt(qty) or 1
	item = (
		frappe.db.get_value(
			"Item", item_code, ["stock_uom", "weight_per_unit", "weight_uom", "wt_bay_type"], as_dict=True
		)
		if item_code
		else None
	)
	allowed = _permitted_warehouses()
	levels = [lv for lv in _levels_under(floor) if lv.name in allowed]
	if not levels:
		return None
	from warehouse_management.api.space import booked

	names = [lv.name for lv in levels]
	taken = booked(names)
	caps = _capacities(names)
	level_of = {n: n for n in names} | {t: loc for t, (loc, _id) in totes_at(names).items()}
	stock = {}
	for b in frappe.db.sql(
		"""
		SELECT b.warehouse, i.stock_uom, i.weight_per_unit, i.weight_uom, SUM(b.actual_qty) AS qty
		FROM `tabBin` b INNER JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(w)s AND b.actual_qty != 0
		GROUP BY b.warehouse, i.stock_uom, i.weight_per_unit, i.weight_uom
	""",
		{"w": tuple(level_of)},
		as_dict=True,
	):
		level = stock.setdefault(level_of[b.warehouse], {"by_uom": {}, "kg": 0.0, "any": False})
		level["any"] = True
		level["by_uom"][b.stock_uom] = level["by_uom"].get(b.stock_uom, 0) + flt(b.qty)
		level["kg"] += flt(b.qty) * (kg_per_unit(b.stock_uom, b.weight_per_unit, b.weight_uom) or 0)

	item_kg = qty * (kg_per_unit(item.stock_uom, item.weight_per_unit, item.weight_uom) or 0) if item else 0
	for lv in levels:
		if lv.name in taken and taken[lv.name].item_code != item_code:
			continue
		held = stock.get(lv.name, {"by_uom": {}, "kg": 0.0, "any": False})
		if item and item.wt_bay_type and lv.bay_type and item.wt_bay_type != lv.bay_type:
			continue
		level_caps = caps.get(lv.name, {})
		if item and level_caps.get(item.stock_uom):
			if held["by_uom"].get(item.stock_uom, 0) + qty > level_caps[item.stock_uom]:
				continue
		elif held["any"]:
			continue  # no capacity defined for this UOM: only an empty level counts as free
		if flt(lv.max_kg) and held["kg"] + item_kg > flt(lv.max_kg):
			continue
		return {"warehouse": lv.name, "label": lv.label}
	return None


@frappe.whitelist()
def get_plans(warehouse: str):
	"""{floor: its drawing and the scale} for the floors at or under `warehouse` where drawings are enabled."""
	from warehouse_management.api.insights import _where_enabled

	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	b = _floor_bounds(warehouse)
	floors = frappe.get_list(
		"Warehouse",
		filters={
			"lft": [">=", b.lft],
			"rgt": ["<=", b.rgt],
			"wt_warehouse_type": "Floor",
			"wt_plan": ["is", "set"],
			"wt_plan_width": [">", 0],
		},
		fields=["name", "wt_plan as url", "wt_plan_width as width", "wt_plan_x as x", "wt_plan_y as y"],
		limit_page_length=0,
	)
	on = _where_enabled([f.name for f in floors], lambda s: cint(s.get("enable_floor_plan")))
	return {f.pop("name"): f for f in floors if f.name in on}
