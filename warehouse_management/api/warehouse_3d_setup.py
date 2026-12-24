import json
from collections import Counter

import frappe
from frappe import _
from frappe.utils import cint

from warehouse_management.api.warehouse_3d import (
	ROLES,
	TOTE,
	_build_locations,
	_get_doc_for_write,
	_location_plan,
	_require_edit_permission,
	_require_view_permission,
)


@frappe.whitelist()
def is_setup_complete():
	"""True once there is a Floor: without one the map has nothing to draw."""
	_require_view_permission()
	return bool(frappe.db.exists("Warehouse", {"wt_warehouse_type": "Floor", "disabled": 0}))


def _list_warehouses(company, fields):
	filters = {"company": company} if company else {}
	return frappe.get_list("Warehouse", filters=filters, fields=fields, limit_page_length=0)


def _depth_fn(by_name):
	def _depth(wh_name, _seen=None):
		_seen = _seen or set()
		if wh_name in _seen:
			return 0  # cycle guard
		_seen.add(wh_name)
		w = by_name.get(wh_name)
		if not w or not w.parent_warehouse or w.parent_warehouse not in by_name:
			return 1
		return 1 + _depth(w.parent_warehouse, _seen)

	return _depth


@frappe.whitelist()
def scan_warehouse_tree(company: str | None = None):
	"""
	Walk the existing Warehouse parent_warehouse tree (no relabeling) and
	return a summary grouped by depth, so the setup wizard can ask the
	admin to assign a role (Building/Floor/Zone/Slot/Level/Skip) per depth.
	"""
	_require_edit_permission()

	warehouses = _list_warehouses(
		company, ["name", "warehouse_name", "parent_warehouse", "is_group", "disabled"]
	)
	if not warehouses:
		return {"depths": [], "total_warehouses": 0, "uniform": True}

	_depth = _depth_fn({w.name: w for w in warehouses})
	parents = {w.parent_warehouse for w in warehouses}

	depth_map = {}
	for w in warehouses:
		if w.disabled:
			continue
		depth_map.setdefault(_depth(w.name), []).append(w)

	depths = []
	for d in sorted(depth_map.keys()):
		items = depth_map[d]
		sample = sorted(items, key=lambda x: x.warehouse_name)[:5]
		depths.append(
			{
				"depth": d,
				"count": len(items),
				"sample_names": [i.warehouse_name for i in sample],
				"is_leaf": all(i.name not in parents for i in items),
				"all_group": all(i.is_group for i in items),
				"all_leaf_wh": all(not i.is_group for i in items),
			}
		)

	return {
		"depths": depths,
		"total_warehouses": len(warehouses),
		"max_depth": max(depth_map.keys()) if depth_map else 0,
		"min_depth": min(depth_map.keys()) if depth_map else 0,
	}


@frappe.whitelist(methods=["POST"])
def apply_depth_mapping(mapping: str | list, company: str | None = None):
	"""
	mapping: JSON list like [{"depth": 1, "role": "Building"}, {"depth": 2, "role": "Floor"}, ...]
	role is one of: Building, Floor, Zone (may repeat at several depths), Slot, Level, Skip.
	Tote warehouses (owned by Storage Bins) are never relabelled
	Writes wt_warehouse_type to every warehouse at each mapped depth (via Document.save, so
	permissions and Version history apply). Does not rename, move, or otherwise alter the tree.
	"""
	_require_edit_permission()

	if isinstance(mapping, str):
		mapping = json.loads(mapping)

	valid_roles = set(ROLES)
	depth_to_role = {int(m["depth"]): m["role"] for m in mapping if m.get("role") in valid_roles}
	if not depth_to_role:
		frappe.throw(_("No valid role mapping provided."))

	warehouses = _list_warehouses(company, ["name", "parent_warehouse", "disabled", "wt_warehouse_type"])
	_depth = _depth_fn({w.name: w for w in warehouses})

	updated = 0
	for w in warehouses:
		if w.disabled or w.wt_warehouse_type == TOTE:
			continue
		role = depth_to_role.get(_depth(w.name))
		if role:
			doc = _get_doc_for_write(w.name)
			if doc.get("wt_warehouse_type") != role:
				doc.wt_warehouse_type = role
				doc.save()
			updated += 1

	return {"ok": True, "updated": updated}


@frappe.whitelist()
def get_setup_summary():
	"""Returns counts per wt_warehouse_type, for the wizard's review/preview step."""
	_require_edit_permission()
	rows = frappe.get_list(
		"Warehouse",
		filters={"wt_warehouse_type": ["is", "set"], "disabled": 0},
		pluck="wt_warehouse_type",
		limit_page_length=0,
	)
	return dict(Counter(rows))


@frappe.whitelist(methods=["POST"])
def create_layout(
	company: str,
	building: str,
	floor: str,
	bays: str,
	rows: int,
	tiers: int,
	uom: str | None = None,
	capacity: float = 0,
	preview: int = 0,
):
	"""Start from nothing: a Building (or one that is already there), a new Floor in it, and its racks, one Slot per
	bay and row with one Level per tier. `preview` creates nothing and returns the counts, or what is in the way."""
	_require_edit_permission()
	frappe.has_permission("Warehouse", "create", throw=True)
	building, floor = (building or "").strip(), (floor or "").strip()
	try:
		plan = _location_plan(bays, cint(tiers), cint(rows), "{bay}{tier}{row:02d}", "{bay}-{row:02d}")
		parent = _check_layout(company, building, floor, plan)
	except frappe.ValidationError as e:
		if not cint(preview):
			raise
		frappe.clear_last_message()  # shown in the form while typing, not as a dialog
		return {"problem": str(e)}
	levels = sum(len(names) for *_x, names in plan)
	if cint(preview):
		sample = plan[0][3][:2] + plan[-1][3][-1:]
		return {"slots": len(plan), "levels": levels, "sample": sample, "new_building": not parent}

	def make(name, role, under):
		return (
			frappe.get_doc(
				doctype="Warehouse",
				warehouse_name=name,
				company=company,
				parent_warehouse=under,
				is_group=1,
				wt_warehouse_type=role,
			)
			.insert()
			.name
		)

	root = frappe.db.get_value(
		"Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["in", ["", None]]}
	)
	parent = parent or make(building, "Building", root)
	new_floor = make(floor, "Floor", parent)
	made = _build_locations(new_floor, company, plan, levels, uom, capacity)
	return {
		"building": parent,
		"floor": new_floor,
		"slots": len(plan),
		"levels": levels,
		"queued": made.get("queued"),
	}


def _check_layout(company, building, floor, plan):
	"""The Building to build in when it exists already, else None. Throws when a name is taken: a warehouse name is
	used once per company, and racks must not end up mixed into another floor."""
	if not building or not floor:
		frappe.throw(_("Name the building and the floor."))
	names = [n for _bay, _row, slot, levels in plan for n in (slot, *levels)]
	if len({n.lower() for n in [building, floor, *names]}) < len(names) + 2:
		frappe.throw(
			_(
				"Two locations would get the same name. Use each rack name once, and other names for the building and floor."
			)
		)
	existing = {
		w.warehouse_name.lower(): w
		for w in frappe.get_all(
			"Warehouse",
			filters={"company": company},
			fields=["name", "warehouse_name", "wt_warehouse_type", "is_group", "disabled"],
			limit_page_length=0,
		)
	}
	old = existing.get(building.lower())
	if old and (old.wt_warehouse_type != "Building" or not old.is_group or old.disabled):
		frappe.throw(
			_("{0} exists already and is not a building in use. Choose another name.").format(building)
		)
	if floor.lower() in existing:
		frappe.throw(_("{0} exists already. Choose another floor name.").format(floor))
	taken = [n for n in names if n.lower() in existing]
	if taken:
		frappe.throw(
			_("{0} exists already in this company. Use other rack names, for example E-H or 1-4.").format(
				taken[0]
			)
		)
	return old and old.name
