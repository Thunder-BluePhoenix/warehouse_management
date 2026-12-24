"""Where levels stand, so that "near" means something: positions in metres from the map, and the distance between them."""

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
