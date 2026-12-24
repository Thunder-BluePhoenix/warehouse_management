"""Where levels stand, so that "near" means something: positions in metres from the map, and the distance between them."""

from itertools import pairwise

import frappe
from frappe.utils import cint, flt

BAY, AISLE = 1.5, 3.0  # metres between bays and rows that were never placed on the map
OTHER_FLOOR = 100.0  # what changing floor costs, in metres walked


def places(levels):
	"""{level: (floor, x, y)}. A slot stands where the map editor put it, else by its row and column."""
	out = {}
	for r in frappe.db.sql(
		"""
		SELECT lv.name, sl.wt_placed AS placed, sl.wt_pos_x AS x, sl.wt_pos_y AS y, sl.wt_row AS `row`, sl.wt_col AS col,
			(SELECT f.name FROM `tabWarehouse` f WHERE f.lft < lv.lft AND f.rgt > lv.rgt
				AND f.wt_warehouse_type = 'Floor' ORDER BY f.lft DESC LIMIT 1) AS floor
		FROM `tabWarehouse` lv JOIN `tabWarehouse` sl ON sl.name = lv.parent_warehouse
		WHERE lv.name IN %(levels)s
	""",
		{"levels": tuple(levels) or ("",)},
		as_dict=True,
	):
		at = (flt(r.x), flt(r.y)) if cint(r.placed) else (cint(r.col) * BAY, cint(r.row) * AISLE)
		out[r.name] = (r.floor, *at)
	return out


def distance(a, b):
	"""Metres walked between two places, along the aisles."""
	if not a or not b:
		return OTHER_FLOOR
	return abs(a[1] - b[1]) + abs(a[2] - b[2]) + (0 if a[0] == b[0] else OTHER_FLOOR)


def order(levels, start=None, end=None):
	"""(the levels in a short walking order, metres walked): always to the nearest next one, then crossings are undone.
	ponytail: not the proven shortest walk; an exact solver is only worth it if pickers notice."""
	at = places([*levels, start, end])
	left, here, walk = sorted(set(levels)), at.get(start), []
	while left:
		# without a start: from the corner of the floor
		nearest = min(left, key=lambda lv: distance(here, at.get(lv)) if here else (at.get(lv) or ("", 0, 0)))
		left.remove(nearest)
		walk.append(nearest)
		here = at.get(nearest)

	def metres(path):
		stops = [at.get(lv) for lv in (start, *path, end) if lv in at or lv in path]
		return sum(distance(a, b) for a, b in pairwise(stops)) if path else 0

	best = metres(walk)
	if len(walk) <= 60:  # above that the first pass has to do
		better = True
		while better:
			better = False
			for i in range(len(walk) - 1):
				for j in range(i + 2, len(walk) + 1):
					turned = walk[:i] + walk[i:j][::-1] + walk[j:]
					if (m := metres(turned)) < best - 0.01:
						walk, best, better = turned, m, True
	return walk, best


@frappe.whitelist()
def get_route(warehouse: str, pick_list: str | None = None):
	"""The walk for one open Pick List, or without one the Pick Lists to choose from."""
	from frappe import _

	from warehouse_management.api.scan import get_pick
	from warehouse_management.api.space import _levels, located

	levels = _levels(warehouse, "enable_walking_route")
	if not pick_list:
		rows = frappe.db.sql(
			"""SELECT p.name, COUNT(*) AS n FROM `tabPick List` p JOIN `tabPick List Item` i ON i.parent = p.name
			WHERE p.docstatus = 0 AND i.picked_qty < i.stock_qty AND p.name IN %(mine)s
				AND (i.warehouse IN %(levels)s OR i.warehouse IN (
					SELECT t.warehouse FROM `tabStorage Bin` t WHERE t.location IN %(levels)s))
			GROUP BY p.name ORDER BY p.creation""",
			{
				"levels": tuple(levels) or ("",),
				"mine": tuple(
					frappe.get_list("Pick List", {"docstatus": 0}, pluck="name", limit_page_length=0)
				)
				or ("",),
			},
			as_dict=True,
		)
		return {
			"rows": [
				{"title": r.name, "text": _("{0} lines to pick").format(r.n), "args": {"pick_list": r.name}}
				for r in rows
			],
			"none": _("No open Pick List here."),
		}
	pick = get_pick(pick_list)
	stops = {}
	for r in pick["rows"]:
		if r["picked"] < r["qty"] and r["level"]:
			stops.setdefault(r["level"], []).append(f"{r['qty'] - r['picked']:g} x {r['item_code']}")
	return {
		"note": _("{0}: {1} stops, about {2} m").format(pick_list, len(stops), f"{pick['metres'] or 0:.0f}"),
		"rows": located(
			[
				{"title": f"{i}. {lv}", "text": ", ".join(what), "warehouse": lv}
				for i, (lv, what) in enumerate(stops.items(), 1)
			]
		),
		"none": _("Everything is picked."),
		"legend": [
			{"color": "#22c55e", "label": _("Next stop")},
			{"color": "#3b82f6", "label": _("Later stops")},
		],
		"levels": {
			lv: [min(i, 1), f"{i + 1}. {', '.join(what)}"] for i, (lv, what) in enumerate(stops.items())
		},
		"path": list(stops),
	}
