# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

from collections import Counter

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from warehouse_management.api.warehouse_3d import _capacities, _levels_under
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class LayoutTrial(Document):
	"""A floor to play with: its racks as a table, compared with the real floor. It never changes a warehouse."""

	def before_insert(self):
		self._may_use()
		self.company = frappe.db.get_value("Warehouse", self.floor, "company")
		if not self.racks:
			self.set("racks", _racks_of(self.floor))

	def validate(self):
		if frappe.db.get_value("Warehouse", self.floor, "wt_warehouse_type") != "Floor":
			frappe.throw(_("{0} is not a Floor.").format(self.floor))

	def _may_use(self):
		frappe.has_permission("Warehouse", "read", self.floor, throw=True)
		settings = settings_for(self.floor)
		if not cint(settings.get("enable_layout_trial")):
			frappe.throw(_("Layout trials are not enabled in WMS Settings."), frappe.PermissionError)
		if settings.trial_role and settings.trial_role not in frappe.get_roles():
			frappe.throw(
				_("Only the role {0} may create a trial.").format(settings.trial_role), frappe.PermissionError
			)

	@frappe.whitelist()
	def compare(self):
		"""{today, trial}: bays, levels, floor space, weight, and capacity per unit."""
		self.check_permission("read")
		self._may_use()
		return {"today": _sum(_racks_of(self.floor), self.aisle_today), "trial": _sum(self.racks, self.aisle)}


def _racks_of(floor):
	"""The racks of a real floor: bays of one row that are alike become one line."""
	levels = _levels_under(floor)
	caps = _capacities([lv.name for lv in levels] or [""])
	slots = {
		s.name: s
		for s in frappe.get_all(
			"Warehouse",
			{"name": ["in", list({lv.slot for lv in levels}) or [""]]},
			["name", "wt_row", "wt_length", "wt_breadth"],
			order_by="wt_row, wt_col, name",
		)
	}
	on = {}
	for lv in levels:
		on.setdefault(lv.slot, []).append(lv)
	bays = Counter()
	for name, slot in slots.items():
		mine = on[name]
		held = Counter(next(iter(caps.get(lv.name, {}).items()), (None, 0)) for lv in mine)
		uom, capacity = held.most_common(1)[0][0]
		kg = Counter(flt(lv.max_kg) for lv in mine).most_common(1)[0][0]
		bays[
			cint(slot.wt_row),
			len(mine),
			flt(slot.wt_length) or 1.5,
			flt(slot.wt_breadth) or 1.2,
			capacity,
			uom,
			kg,
		] += 1
	return [
		frappe._dict(
			row_label=str(row),
			bays=n,
			tiers=tiers,
			bay_width=width,
			bay_depth=depth,
			capacity=capacity,
			uom=uom,
			max_kg=kg,
		)
		for (row, tiers, width, depth, capacity, uom, kg), n in bays.items()
	]


def _sum(racks, aisle):
	out = {"bays": 0, "levels": 0, "kg": 0.0, "area": 0.0, "capacity": {}, "rows": []}
	rows = {}
	for r in racks:
		n = cint(r.bays) * cint(r.tiers)
		out["bays"] += cint(r.bays)
		out["levels"] += n
		out["kg"] += n * flt(r.max_kg)
		if r.uom and flt(r.capacity):
			out["capacity"][r.uom] = out["capacity"].get(r.uom, 0) + n * flt(r.capacity)
		row = rows.setdefault(
			r.row_label or str(len(rows) + 1), {"long": 0.0, "deep": 0.0, "bays": 0, "tiers": 0}
		)
		row["long"] += cint(r.bays) * flt(r.bay_width)
		row["deep"] = max(row["deep"], flt(r.bay_depth))
		row["bays"] += cint(r.bays)
		row["tiers"] = max(row["tiers"], cint(r.tiers))
	out["rows"] = [{"label": label, **row} for label, row in rows.items()]
	# every row has an aisle in front of it, as long as the longest row
	out["area"] = max((r["long"] for r in out["rows"]), default=0) * sum(
		r["deep"] + flt(aisle) for r in out["rows"]
	)
	return out
