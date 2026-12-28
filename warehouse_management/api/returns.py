"""Returns by scan: what a customer sent back is scanned against the Delivery Note it left with, and goes onto a level
again or to the place for damaged goods.

ERPNext makes the return (a Delivery Note with Is Return ticked) and checks that no more comes back than was sent. The
credit note is left to whoever does the accounts. Off until Enable Returns by Scan is ticked in the WMS Settings of the
place the goods were shipped from."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api.scan import _target_warehouse, resolve
from warehouse_management.api.warehouse_3d import _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
)

DEFAULT_REASONS = ("Damaged", "Wrong item", "Not wanted", "Could not be delivered")


def _require(note):
	settings = settings_for(next((r.warehouse for r in note.items if r.warehouse), None))
	if not cint(settings.get("enable_returns")):
		frappe.throw(_("Returns by scan are not enabled in WMS Settings here."), frappe.PermissionError)
	return settings


def _note(delivery_note, ptype="read"):
	note = frappe.get_doc("Delivery Note", delivery_note)
	note.check_permission(ptype)
	if note.docstatus != 1 or note.is_return:
		frappe.throw(_("{0} is not a Delivery Note that was shipped.").format(delivery_note))
	return note


def _shipped_with(serial_no):
	"""The last Delivery Note a serial no left with."""
	row = frappe.db.sql(
		"""
		SELECT b.voucher_no FROM `tabSerial and Batch Entry` e
		JOIN `tabSerial and Batch Bundle` b ON b.name = e.parent
		WHERE e.serial_no = %s AND b.voucher_type = 'Delivery Note' AND b.type_of_transaction = 'Outward'
			AND b.docstatus = 1 AND b.is_cancelled = 0
		ORDER BY b.creation DESC LIMIT 1
	""",
		serial_no,
	)
	return row[0][0] if row else None


@frappe.whitelist()
def find(code: str):
	"""The Delivery Note behind a code: its own number, a courier's tracking no, or a serial no that was shipped."""
	_require_view_permission()
	code = (code or "").strip()
	name = (
		frappe.db.exists("Delivery Note", code)
		or frappe.db.get_value("Courier Parcel", {"tracking_no": code}, "delivery_note")
		or _shipped_with(code)
	)
	if not name:
		frappe.throw(
			_("No delivery found for {0}. Scan the Delivery Note, the courier label or a serial no.").format(
				frappe.bold(code)
			)
		)
	return get_note(name)


@frappe.whitelist()
def get_note(delivery_note: str):
	"""What was shipped and how much of it can still come back, in stock units."""
	from erpnext.controllers.sales_and_purchase_return import (
		get_returned_qty_map_for_row,
		get_stock_qty_left_to_return,
	)

	note = _note(delivery_note)
	settings = _require(note)
	parts = {}
	for p in note.packed_items:
		parts.setdefault(p.parent_detail_docname, []).append(p.item_code)
	rows = []
	for r in note.items:
		item = frappe.get_cached_value("Item", r.item_code, ["has_serial_no", "has_batch_no"], as_dict=True)
		back = get_returned_qty_map_for_row(note.name, note.customer, r.name, "Delivery Note")
		rows.append(
			{
				"row": r.name,
				"item_code": r.item_code,
				"item_name": r.item_name,
				"uom": r.stock_uom,
				"qty": flt(r.qty) * (flt(r.conversion_factor) or 1),
				"left": max(flt(get_stock_qty_left_to_return(r, back.qty_in_stock_uom), 6), 0),
				"has_serial_no": item.has_serial_no,
				"has_batch_no": item.has_batch_no,
				"parts": parts.get(r.name, []),
			}
		)
	return {
		"name": note.name,
		"customer": note.customer,
		"customer_name": note.customer_name,
		"rows": rows,
		"level": settings.get("returns_level"),
		"damaged_level": settings.get("returns_damaged_level"),
		"reasons": fieldnames(settings.get("return_reasons")) or list(DEFAULT_REASONS),
	}


@frappe.whitelist(methods=["POST"])
def post(delivery_note: str, lines: str | list, reason: str | None = None):
	"""Book the scanned goods in again. lines: [{item_code, qty, target, damaged, serial_no?, batch_no?}]"""
	from erpnext.controllers.sales_and_purchase_return import make_return_doc, map_in_stock_uom

	if isinstance(lines, str):
		lines = json.loads(lines)
	if not lines:
		frappe.throw(_("Nothing scanned yet."))
	note = _note(delivery_note)
	settings = _require(note)
	doc = make_return_doc("Delivery Note", note.name)
	can_come_back = {}
	for r in list(doc.items):
		if not r.uom or r.uom != r.stock_uom:
			left = flt(r.qty) * (flt(r.conversion_factor) or 1)
			map_in_stock_uom(r)
			r.qty = flt(left, 6)
		can_come_back.setdefault(r.item_code, []).append([r, abs(flt(r.qty))])
	packed = {p.parent_detail_docname for p in doc.packed_items}

	rows = []
	for line in lines:
		item = frappe.get_cached_value(
			"Item", line["item_code"], ["has_serial_no", "has_batch_no"], as_dict=True
		)
		if item.has_serial_no and not line.get("serial_no"):
			frappe.throw(_("Scan each serial no of {0}.").format(line["item_code"]))
		if item.has_batch_no and not item.has_serial_no and not line.get("batch_no"):
			frappe.throw(_("Scan the batch of {0}.").format(line["item_code"]))
		qty = 1 if line.get("serial_no") else flt(line.get("qty"))
		if qty <= 0:
			frappe.throw(_("Qty must be greater than 0."))
		target = _where_to(line, settings, note.company)
		for source in can_come_back.get(line["item_code"], []):
			row, left = source
			take = min(qty, left)
			if take <= 0:
				continue
			source[1] -= take
			qty -= take
			back = {
				**row.as_dict(no_default_fields=True),
				"qty": -take,
				"warehouse": target,
				"serial_and_batch_bundle": None,
				"use_serial_batch_fields": 1 if line.get("serial_no") or line.get("batch_no") else 0,
				"serial_no": line.get("serial_no"),
				"batch_no": line.get("batch_no"),
			}
			rows.append(back)
			if qty <= 0:
				break
		if qty > 1e-6:
			frappe.throw(
				_("{0}: {1} more than can still come back on {2}.").format(
					frappe.bold(line["item_code"]), f"{qty:g}", note.name
				),
				title=_("Too many"),
			)
	if packed:
		doc.set("packed_items", [])  # ERPNext lists the parts of a set again, at the place the set goes to
	doc.set("items", [])
	for row in rows:
		doc.append("items", row)
	doc.set_warehouse = None
	doc.run_method("calculate_taxes_and_totals")
	# Selling Settings can refuse an item that was typed twice. Here every row answers a row of the delivery,
	# so two serial nos, or goods of two levels that go back to one, are no mistake.
	doc.validate_for_duplicate_items = lambda: None
	doc.insert()
	doc.submit()
	if reason:
		doc.add_comment("Comment", _("Returned: {0}").format(frappe.utils.escape_html(reason)))
	return doc.name


def _where_to(line, settings, company):
	if cint(line.get("damaged")):
		if not settings.get("returns_damaged_level"):
			frappe.throw(_("Set Damaged Returns Go To in WMS Settings first."))
		return settings.returns_damaged_level
	if line.get("target"):
		return _target_warehouse(line["target"], company)
	if not settings.get("returns_level"):
		frappe.throw(_("Scan the level the goods go to."))
	return settings.returns_level


@frappe.whitelist()
def check(code: str, delivery_note: str):
	"""One scan of returned goods: which line of the delivery it is."""
	found = resolve(code)
	if found["kind"] not in ("item", "serial", "batch"):
		return found
	note = _note(delivery_note)
	_require(note)
	if not any(r.item_code == found["item_code"] for r in note.items):
		whole = next((p.parent_item for p in note.packed_items if p.item_code == found["item_code"]), None)
		if whole:
			frappe.throw(
				_("{0} was sent as a part of {1}. Scan {1} to take back the whole set.").format(
					frappe.bold(found["item_code"]), frappe.bold(whole)
				)
			)
		frappe.throw(_("{0} was not on {1}.").format(frappe.bold(found["code"]), note.name))
	if found["kind"] == "serial" and _shipped_with(found["serial_no"]) != note.name:
		frappe.throw(_("Serial No {0} did not leave with {1}.").format(found["serial_no"], note.name))
	return found
