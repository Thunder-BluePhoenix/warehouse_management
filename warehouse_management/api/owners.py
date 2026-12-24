"""Zone owners: who is responsible for each area of the map, and how the area is doing.

The Responsible Person is set on a Warehouse (a building, floor, zone or slot) and counts for everything under it, until
one further down names somebody else. Off until Enable Zone Owners is ticked in the WMS Settings the level follows."""

import frappe
from frappe import _
from frappe.utils import cint

from warehouse_management.api.insights import (
	_check_counts,
	_check_overfull,
	_level_of,
	_stocked,
	_where_enabled,
)
from warehouse_management.api.problems import get_problems
from warehouse_management.api.warehouse_3d import _floor_bounds, _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _areas(warehouses):
	"""{warehouse: the nearest one at or above it that names a Responsible Person, or None}"""
	rows = frappe.db.sql(
		"""SELECT name, warehouse_name, lft, rgt, wt_responsible FROM `tabWarehouse`
		WHERE name IN %(names)s OR IFNULL(wt_responsible, '') != '' ORDER BY lft DESC""",
		{"names": tuple(warehouses) or ("",)},
		as_dict=True,
	)
	named, wanted = [r for r in rows if r.wt_responsible], set(warehouses)
	return {
		w.name: next((a for a in named if a.lft <= w.lft and a.rgt >= w.rgt), None)
		for w in rows
		if w.name in wanted
	}


def responsible_for(warehouse):
	if not warehouse or not cint(settings_for(warehouse).get("enable_zone_owners")):
		return None
	area = _areas([warehouse]).get(warehouse)
	return area.wt_responsible if area else None


@frappe.whitelist()
def get_owners(warehouse: str):
	"""The areas under `warehouse` with their person and measures: {areas, level_area}. The levels that nobody is
	responsible for come last, as one area without a person."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	settings, b = settings_for(warehouse), _floor_bounds(warehouse)
	found = {
		w.name: w
		for w in frappe.get_list(
			"Warehouse",
			filters={
				"lft": [">=", b.lft],
				"rgt": ["<=", b.rgt],
				"wt_warehouse_type": "Level",
				"disabled": 0,
			},
			fields=["name", "wt_max_weight_kg"],
			limit_page_length=0,
		)
	}
	levels = _where_enabled(list(found), lambda s: cint(s.get("enable_zone_owners")))
	if not levels:
		frappe.throw(_("Zone Owners are not enabled in WMS Settings here."), frappe.PermissionError)
	area_of = _areas(levels)
	areas = {}
	for lv in levels:
		a = area_of[lv]
		row = areas.setdefault(
			a.name if a else "",
			{
				"warehouse": a.name if a else None,
				"label": a.warehouse_name if a else None,
				"person": frappe.utils.get_fullname(a.wt_responsible) if a else None,
				"levels": 0,
			},
		)
		row["levels"] += 1

	def tally(key, warehouses):
		for row in areas.values():
			row[key] = 0
		for w in warehouses:
			a = area_of.get(w)
			if (a.name if a else "") in areas:
				areas[a.name if a else ""][key] += 1

	level_of = _level_of(levels)
	if cint(settings.owner_show_fill):
		tally("used", {level_of[w] for w in _stocked(level_of)})
	if cint(settings.owner_show_counts):
		late = _check_counts(levels, level_of, cint(settings.count_overdue_days) or 90)
		tally("uncounted", [r["warehouse"] for r in late["rows"]])
	if cint(settings.owner_show_overfull):
		tally("overfull", [r["warehouse"] for r in _check_overfull(levels, level_of, found)["rows"]])
	if cint(settings.owner_show_problems) and cint(settings.enable_problem_pins):
		places = [p["location"] for p in get_problems(warehouse)]
		area_of.update(_areas(places))
		tally("problems", places)
	return {
		"areas": sorted(areas.values(), key=lambda r: (not r["warehouse"], r["label"] or "")),
		"level_area": {lv: a.name for lv, a in area_of.items() if a and lv in found},
	}
