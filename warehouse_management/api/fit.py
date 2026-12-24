"""Will it fit? Real box sizes against real shelf sizes, before the truck arrives."""

from itertools import permutations

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api.space import Shelves, _item, _levels, booked, located
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def box(item_code):
	"""The sides of one unit in metres, or None when they are not all known."""
	sides = frappe.db.get_value("Item", item_code, ["wt_item_length", "wt_item_width", "wt_item_height"]) or (
		0,
		0,
		0,
	)
	return [flt(s) / 100 for s in sides] if all(flt(s) > 0 for s in sides) else None


def boxes_in(room, one):
	"""How many boxes stand in a room when all of them are turned the same, best way."""
	return max(
		int(room[0] / side[0] + 1e-9) * int(room[1] / side[1] + 1e-9) * int(room[2] / side[2] + 1e-9)
		for side in permutations(one)
	)


class Rooms:
	"""The levels with their inside sizes, and how much of each is still free."""

	def __init__(self, levels, spare):
		self.shelves, self.keep = Shelves(levels), 1 - min(max(spare, 0), 90) / 100
		self.size = {
			w.name: [flt(w.wt_length), flt(w.wt_breadth), flt(w.wt_height)]
			for w in frappe.get_all(
				"Warehouse",
				{"name": ["in", list(levels) or [""]]},
				["name", "wt_length", "wt_breadth", "wt_height"],
			)
			if flt(w.wt_length) > 0 and flt(w.wt_breadth) > 0 and flt(w.wt_height) > 0
		}
		self.used, self.unknown = {}, set()
		for r in frappe.db.sql(
			"""SELECT warehouse, item_code, actual_qty FROM `tabBin`
			WHERE warehouse IN %(whs)s AND actual_qty > 0""",
			{"whs": tuple(self.shelves.level_of) or ("",)},
			as_dict=True,
		):
			lv, one = self.shelves.level_of[r.warehouse], box(r.item_code)
			if one:
				self.used[lv] = self.used.get(lv, 0) + one[0] * one[1] * one[2] * flt(r.actual_qty)
			else:
				self.unknown.add(lv)

	def room(self, lv, item, one):
		"""How many more units go on this level: by size where it is known, else by the capacity set for it."""
		s = self.shelves
		bay = s.levels[lv].bay_type
		if lv in s.rejected or (item.wt_bay_type and bay and item.wt_bay_type != bay):
			return 0
		by_cap = (
			s.caps[lv][item.stock_uom] - s.qty.get(lv, {}).get(item.stock_uom, 0)
			if s.caps.get(lv, {}).get(item.stock_uom)
			else None
		)
		by_size = None
		if one and lv in self.size and lv not in self.unknown:
			length, width, height = self.size[lv]
			free = 1 - self.used.get(lv, 0) / (length * width * height)
			# ponytail: a part-used level counts by the volume left, not by where the boxes stand
			by_size = int(boxes_in(self.size[lv], one) * max(free, 0) * self.keep + 1e-9)
		known = [n for n in (by_cap, by_size) if n is not None]
		if not known:
			return None if s.empty(lv) else 0
		n = int(max(min(known), 0))
		limit = flt(s.levels[lv].max_kg)
		if limit and item.kg:
			n = min(n, int(max(limit - s.kg.get(lv, 0), 0) / item.kg))
		return n

	def put(self, lv, item, one, qty):
		self.shelves.add(lv, item, qty)
		if one:
			self.used[lv] = self.used.get(lv, 0) + one[0] * one[1] * one[2] * qty


@frappe.whitelist()
def get_fit(warehouse: str, purchase_order: str | None = None, item_code: str | None = None, qty: float = 0):
	"""Whether an open Purchase Order, or some of one item, fits under `warehouse`, and on which levels."""
	levels, settings = _levels(warehouse, "enable_fit_check"), settings_for(warehouse)
	if purchase_order:
		doc = frappe.get_doc("Purchase Order", purchase_order.strip())
		doc.check_permission("read")
		lines = [
			(r.item_code, (flt(r.qty) - flt(r.received_qty)) * (flt(r.conversion_factor) or 1))
			for r in doc.items
		]
	elif item_code and flt(qty) > 0:
		lines = [(item_code.strip(), flt(qty))]
	else:
		return {"rows": [], "none": _("Name a Purchase Order, or an item and a quantity.")}
	rooms, taken = Rooms(levels, flt(settings.fit_spare_percent)), set(booked(levels))
	rows, colors, missing, unsure = [], {}, [], []
	for code, need in lines:
		if need <= 0 or not frappe.get_cached_value("Item", code, "is_stock_item"):
			continue
		item, one = _item(code), box(code)
		if not one:
			unsure.append(code)
		room = {lv: rooms.room(lv, item, one) for lv in levels if lv not in taken}
		left = need
		# what needs the fewest levels first
		for lv in sorted((lv for lv in room if room[lv]), key=lambda lv: -room[lv]):
			n = min(room[lv], left)
			rooms.put(lv, item, one, n)
			left -= n
			text = f"{n:g} x {code}"
			colors[lv] = [0, f"{colors[lv][1]}, {text}" if lv in colors else text]
			rows.append({"title": lv, "text": text, "warehouse": lv})
			if left <= 0:
				break
		if left > 0:
			missing.append(_("{0} of {1} {2} do not fit").format(f"{left:g}", f"{need:g}", code))
	note = "; ".join(missing) if missing else _("Everything fits.")
	if unsure:
		note += " " + _("Measured by the capacities only, no box size: {0}.").format(
			", ".join(sorted(set(unsure)))
		)
	return {
		"fits": not missing,
		"note": note,
		"rows": located(rows),
		"none": _("No level here has room for it."),
		"legend": [{"color": "#22d3ee", "label": _("Goes here")}],
		"levels": colors,
	}
