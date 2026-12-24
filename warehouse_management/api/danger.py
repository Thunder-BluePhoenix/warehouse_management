"""Goods that must not stand near each other, by the pairs of item groups the customer lists in WMS Settings, and where the
exits and extinguishers are. It helps staff; it does not prove that a building complies with any rule."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.route import distance, places
from warehouse_management.api.space import Shelves, _levels, located
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _groups(name):
	"""The item group and every group below it."""
	b = frappe.db.get_value("Item Group", name, ["lft", "rgt"], as_dict=True)
	if not b:
		return set()
	return set(frappe.get_all("Item Group", {"lft": [">=", b.lft], "rgt": ["<=", b.rgt]}, pluck="name"))


def _pairs(settings):
	return [
		frappe._dict(
			a=p.group_a, b=p.group_b, metres=flt(p.metres), in_a=_groups(p.group_a), in_b=_groups(p.group_b)
		)
		for p in settings.keep_apart or []
	]


def _groups_on(levels):
	"""{level: {item group: an item of it}} for what stands on these levels, totes included."""
	shelves, out = Shelves(levels), {}
	for r in frappe.db.sql(
		"""SELECT b.warehouse, b.item_code, i.item_group FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(whs)s AND b.actual_qty > 0""",
		{"whs": tuple(shelves.level_of) or ("",)},
		as_dict=True,
	):
		out.setdefault(shelves.level_of[r.warehouse], {})[r.item_group] = r.item_code
	return out


def clashes(on, pairs, at, only=None):
	"""[(level, item, other level, other item, metres, pair)] of goods too close together on the same floor.
	ponytail: every level with one group against every level with the other; index them by bay above some thousands."""
	out = []
	for p in pairs:
		side = [
			[(lv, item) for lv, groups in on.items() for g, item in sorted(groups.items()) if g in mine]
			for mine in (p.in_a, p.in_b)
		]
		for lv, item in side[0]:
			for other, item2 in side[1]:
				if (lv, item) == (other, item2) or (only and not only & {lv, other}):
					continue
				if at[lv][0] == at[other][0] and (metres := distance(at[lv], at[other])) <= p.metres:
					out.append((lv, item, other, item2, metres, p))
	return out


def check_incoming(incoming):
	"""`incoming` {(level, item_code)} is about to be put there: warn or refuse, as the settings say, when it comes too
	close to what it must be kept away from."""
	enabled = _where_enabled(list({lv for lv, _i in incoming}), lambda s: cint(s.get("enable_danger_check")))
	by_floor = {}
	for lv, item in incoming:
		if lv in enabled:
			by_floor.setdefault((places([lv]).get(lv) or [None])[0], set()).add((lv, item))
	for floor, new in by_floor.items():
		settings = settings_for(next(iter(new))[0])
		pairs = _pairs(settings)
		if not pairs or not floor:
			continue
		levels = {r.name: r for r in _floor_levels(floor)}
		on, mine = _groups_on(levels), {lv for lv, _i in new}
		for lv, item in new:
			on.setdefault(lv, {})[frappe.get_cached_value("Item", item, "item_group")] = item
		said = [
			_("{0} on {1} would stand {2} m from {3} on {4}.").format(a, lv, f"{metres:g}", b, other)
			for lv, a, other, b, metres, _p in clashes(on, pairs, places(levels), only=mine)
			if (lv, a) in new or (other, b) in new
		]
		if not said:
			continue
		message = "<br>".join(said[:5])
		if settings.danger_action == "Block":
			frappe.throw(message, title=_("Keep these goods apart"))
		frappe.msgprint(message, title=_("Keep these goods apart"), indicator="orange")


def _floor_levels(floor):
	b = frappe.db.get_value("Warehouse", floor, ["lft", "rgt"], as_dict=True)
	return frappe.get_all(
		"Warehouse",
		{"lft": [">", b.lft], "rgt": ["<", b.rgt], "wt_warehouse_type": "Level", "disabled": 0},
		["name", "company"],
	)


@frappe.whitelist()
def get_danger(warehouse: str):
	"""What stands too close together under `warehouse`, and the safety points there."""
	levels = _levels(warehouse, "enable_danger_check")
	pairs, at = _pairs(settings_for(warehouse)), places(levels)
	points = _points(warehouse)
	where = _spots(points)
	out, level = [], {}
	for lv, item, other, item2, metres, p in clashes(_groups_on(levels), pairs, at):
		near = [
			distance(at[lv], where[s.name])
			for s in points
			if s.point_type == "Fire Extinguisher" and where.get(s.name) and where[s.name][0] == at[lv][0]
		]
		out.append(
			{
				"title": _("{0} next to {1}").format(p.a, p.b),
				"text": _("{0} on {1} is {2} m from {3} on {4}; keep {5} m.").format(
					item, lv, f"{metres:g}", item2, other, f"{p.metres:g}"
				)
				+ (" " + _("Extinguisher {0} m away.").format(f"{min(near):g}") if near else ""),
				"warehouse": lv,
				"bad": 1,
			}
		)
		level[lv] = [1, _("Too close to {0}").format(p.b)]
		level[other] = [1, _("Too close to {0}").format(p.a)]
	for s in points:
		out.append(
			{"title": _(s.point_type), "text": s.note or "", "warehouse": s.beside, "point": s.point_type}
		)
	return {
		"rows": located(out),
		"none": _("Nothing stands too close together.")
		if pairs
		else _("List the goods to keep apart in WMS Settings."),
		"legend": [
			{"color": "#22c55e", "label": _("Fine")},
			{"color": "#ef4444", "label": _("Too close together")},
		],
		"levels": level,
		"new": "Safety Point",
	}


def _points(warehouse):
	b = frappe.db.get_value("Warehouse", warehouse, ["lft", "rgt"], as_dict=True)
	return frappe.db.sql(
		"""SELECT p.name, p.point_type, p.beside, p.note FROM `tabSafety Point` p JOIN `tabWarehouse` w ON w.name = p.beside
		WHERE w.lft >= %(lft)s AND w.rgt <= %(rgt)s ORDER BY p.point_type, p.beside""",
		b,
		as_dict=True,
	)


def _spots(points):
	"""{safety point: (floor, x, y)}: beside a level, or beside a whole slot."""
	first = {}
	for s in points:
		first[s.name] = (
			frappe.db.get_value(
				"Warehouse", {"parent_warehouse": s.beside, "wt_warehouse_type": "Level"}, "name"
			)
			or s.beside
		)
	at = places(first.values())
	return {name: at.get(lv) for name, lv in first.items()}
