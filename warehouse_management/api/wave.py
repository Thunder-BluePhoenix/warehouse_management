"""Wave picking: several orders in one walk, then sorted into a box per delivery at the bench.

A wave is an ordinary ERPNext Pick List that holds more than one Sales Order: ERPNext plans the stock and makes the
Delivery Notes. This adds the safe way to build one, and the Sort task of WMS Scan. Off until Enable Wave Picking is
ticked in the WMS Settings of the warehouse that is picked from."""

import json

import frappe
from frappe import _
from frappe.utils import flt

from warehouse_management.api.refill import _enabled as refill_enabled
from warehouse_management.api.scan import (
	in_package,
	line_matches,
	open_package,
	pack_lines,
	put_in_package,
	resolve,
	wave_enabled,
)
from warehouse_management.api.warehouse_3d import _floor_bounds, _require_view_permission

MAX_ORDERS = 50  # one walk; also keeps the request short


def _require_enabled(warehouse):
	if not wave_enabled(warehouse):
		frappe.throw(_("Wave Picking is not enabled in WMS Settings."), frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def create_wave(orders: str | list, warehouse: str):
	"""One draft Pick List for these Sales Orders, picked from under `warehouse`; the earliest delivery date gets the
	stock first. Orders that cannot be picked are left out and returned with the reason."""
	from erpnext.selling.doctype.sales_order.sales_order import create_pick_list

	orders = list(dict.fromkeys(json.loads(orders) if isinstance(orders, str) else orders))
	if len(orders) > MAX_ORDERS:
		frappe.throw(_("A wave can hold {0} orders at most.").format(MAX_ORDERS))
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	_require_enabled(warehouse)
	company = frappe.db.get_value("Warehouse", warehouse, "company")
	_lock(orders)

	skipped, pick = {}, frappe.new_doc("Pick List")
	pick.pick_manually = 1  # do not plan locations until every order is on it
	chosen = _usable(orders, company, skipped)
	for order in chosen:
		before = len(pick.locations)
		pick = create_pick_list(order, pick)
		if len(pick.locations) == before:
			skipped[order] = _("nothing left to pick")
	needed = _by_order(pick)
	if needed:
		customers = set(frappe.get_all("Sales Order", {"name": ["in", list(needed)]}, pluck="customer"))
		pick.update({"company": company, "purpose": "Delivery", "parent_warehouse": warehouse})
		if len(customers) > 1:
			pick.customer = pick.customer_name = None
		_prefer_picking_levels(pick, warehouse)
		pick.pick_manually = 0
		pick.set_item_locations()
	planned = _by_order(pick)
	for order in needed:
		if order not in planned:
			skipped[order] = _("nothing in stock here")
	if not planned:
		reasons = "<br>".join(f"{frappe.utils.escape_html(o)}: {why}" for o, why in skipped.items())
		frappe.throw(_("None of these orders can be picked.") + "<br>" + reasons, title=_("No wave"))
	pick.insert()
	return {
		"pick_list": pick.name,
		"orders": list(planned),
		"short": [o for o, qty in planned.items() if flt(needed[o] - qty, 6) > 0],
		"skipped": [{"order": o, "reason": why} for o, why in skipped.items()],
	}


def _lock(orders):
	"""Two people making a wave of the same orders at once would pick them twice: the second one is refused.
	ponytail: a request that began just before the first one committed can still slip by; ERPNext then stops the
	over-pick when the second Pick List is submitted."""
	so = frappe.qb.DocType("Sales Order")
	try:
		frappe.qb.from_(so).select(so.name).where(so.name.isin(orders or [""])).for_update(nowait=True).run()
	except frappe.QueryTimeoutError:
		frappe.throw(_("Someone is working on these orders right now. Try again in a moment."))


def _usable(orders, company, skipped):
	from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
		get_sre_reserved_qty_details_for_voucher,
	)

	# an order counts as picked only once its Pick List is submitted, so an open one must be looked for
	busy = dict(
		frappe.get_all(
			"Pick List Item",
			{"sales_order": ["in", orders or [""]], "docstatus": 0},
			["sales_order", "parent"],
			as_list=True,
		)
	)
	found = {
		o.name: o
		for o in frappe.get_list(
			"Sales Order",
			filters={"name": ["in", orders or [""]]},
			fields=["name", "company", "docstatus", "status", "delivery_date"],
			limit_page_length=0,
		)
	}
	for name in orders:
		o = found.get(name)
		if not o or o.docstatus != 1 or o.status in ("Closed", "On Hold", "Completed"):
			skipped[name] = _("not open")
		elif o.company != company:
			skipped[name] = _("belongs to {0}").format(o.company)
		elif name in busy:
			skipped[name] = _("already on Pick List {0}").format(busy[name])
		elif get_sre_reserved_qty_details_for_voucher("Sales Order", name):
			skipped[name] = _("has reserved stock; unreserve it first")
	return sorted((n for n in orders if n not in skipped), key=lambda n: (str(found[n].delivery_date), n))


def _by_order(pick):
	out = {}
	for r in pick.locations:
		if r.sales_order:
			out[r.sales_order] = out.get(r.sales_order, 0) + flt(r.stock_qty)
	return out


def _prefer_picking_levels(pick, warehouse):
	"""Take items from their picking level (Refill Rule) first; ERPNext looks elsewhere for what it lacks.
	Batch and serial items keep ERPNext's own order (expiry, first in)."""
	b = _floor_bounds(warehouse)
	face = {
		r.item_code: r.warehouse
		for r in frappe.db.sql(
			"""
			SELECT r.item_code, r.warehouse FROM `tabRefill Rule` r
			JOIN `tabWarehouse` w ON w.name = r.warehouse AND w.disabled = 0
			JOIN `tabItem` i ON i.name = r.item_code AND i.has_batch_no = 0 AND i.has_serial_no = 0
			WHERE r.disabled = 0 AND r.item_code IN %(items)s AND w.lft >= %(lft)s AND w.rgt <= %(rgt)s
			ORDER BY r.warehouse DESC
		""",
			{"items": tuple({r.item_code for r in pick.locations}), "lft": b.lft, "rgt": b.rgt},
			as_dict=True,
		)
	}
	on = refill_enabled(list(set(face.values())))
	for r in pick.locations:
		if face.get(r.item_code) in on:
			r.warehouse = face[r.item_code]


# ── sorting at the bench ───────────────────────────────────


def _pieces(line):
	"""Stock units per unit of this line: the picker holds pieces, a delivery may count in boxes of 12."""
	return 1 if line.doctype == "Packed Item" else flt(line.conversion_factor) or 1


def _boxes(pick_list):
	"""[(box number, Delivery Note)] of a finished wave. The number follows creation, so it never changes."""
	pick = frappe.get_doc("Pick List", pick_list)
	pick.check_permission("read")
	if pick.docstatus != 1:
		frappe.throw(_("Finish the pick {0} first.").format(pick_list))
	_require_enabled(pick.parent_warehouse or pick.locations[0].warehouse)
	names = frappe.get_all(
		"Delivery Note Item",
		{"against_pick_list": pick_list, "docstatus": ["<", 2]},
		pluck="parent",
		distinct=True,
		order_by=None,
	)
	names = frappe.get_all(
		"Delivery Note", {"name": ["in", names or [""]]}, pluck="name", order_by="creation, name"
	)
	if not names:
		frappe.throw(_("Pick List {0} has no Delivery Notes to sort into.").format(pick_list))
	notes = [frappe.get_doc("Delivery Note", n) for n in names]
	for note in notes:
		note.check_permission("read")
	return list(enumerate(notes, start=1))


@frappe.whitelist()
def get_sort(pick_list: str):
	"""Each box of the wave: who it is for, and what is still to go in."""
	_require_view_permission()
	boxes = []
	for number, note in _boxes(pick_list):
		packing = in_package(open_package(note.name)) if note.docstatus == 0 else {}
		boxes.append(
			{
				"box": number,
				"delivery_note": note.name,
				"customer": note.customer_name or note.customer,
				"orders": sorted({r.against_sales_order for r in note.items if r.against_sales_order}),
				"shipped": note.docstatus == 1,
				"open": bool(packing),
				"rows": [
					{
						"item_code": r.item_code,
						"item_name": r.item_name,
						"batch_no": r.batch_no,
						"qty": flt(flt(r.qty) * _pieces(r), 6),
						"in": flt((flt(r.packed_qty) + packing.get(r.name, 0)) * _pieces(r), 6),
						"uom": r.get("stock_uom") or r.uom,
					}
					for r in pack_lines(note)
				],
			}
		)
	return {"name": pick_list, "boxes": boxes}


@frappe.whitelist(methods=["POST"])
def sort_scan(pick_list: str, code: str, qty: float = 1):
	"""Scan what is in the hand: says which box each piece goes in, and packs it there. `over` fits no box."""
	_require_view_permission()
	scanned = resolve(code)
	if scanned["kind"] not in ("item", "serial", "batch"):
		frappe.throw(_("Scan the item, serial no or batch you are sorting."))
	if scanned["has_serial_no"] and scanned["kind"] != "serial":
		frappe.throw(_("Scan each serial no: every box gets its own."))
	left = 1 if scanned["kind"] == "serial" else (flt(qty) or 1)
	boxes = [(number, note) for number, note in _boxes(pick_list) if note.docstatus == 0]
	lines = [
		(number, note, r) for number, note in boxes for r in pack_lines(note) if line_matches(r, scanned)
	]
	if scanned["kind"] == "item" and len({r.batch_no for _n, _note, r in lines}) > 1:
		frappe.throw(
			_("This wave has more than one batch of {0}: scan the batch.").format(scanned["item_code"])
		)

	placed = {}
	for number, note, line in lines:
		if left <= 0:
			break
		packing = in_package(open_package(note.name)).get(line.name, 0)
		pieces = _pieces(line)
		take = min(left, flt((flt(line.qty) - flt(line.packed_qty) - packing) * pieces, 6))
		if take <= 0:
			continue
		units = flt(take / pieces, 6)
		if units != int(units) and frappe.get_cached_value("UOM", line.uom, "must_be_whole_number"):
			frappe.throw(
				_(
					"Box {0} takes {1} by the {2} of {3}. Set Qty to all the pieces you hold, then scan."
				).format(number, frappe.bold(line.item_code), line.uom, f"{pieces:g}")
			)
		put_in_package(note, line, units)
		left = flt(left - take, 6)
		box = placed.setdefault(number, {"box": number, "customer": note.customer_name, "qty": 0})
		box["qty"] += take
	if not placed:
		frappe.throw(
			_("No box needs {0}. Put it back in stock.").format(frappe.bold(scanned["code"])),
			title=_("Not needed"),
		)
	return {"item_code": scanned["item_code"], "placed": list(placed.values()), "over": left}
