"""Issue material to production by scanning: what a Work Order still needs, taken from the levels it was scanned on."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.warehouse_3d import _require_view_permission


def _order(work_order):
	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("read")
	if doc.docstatus != 1 or doc.status in ("Completed", "Stopped", "Closed", "Cancelled"):
		frappe.throw(_("{0} is not open.").format(work_order))
	if doc.skip_transfer:
		frappe.throw(
			_("{0} takes its material straight from stock: nothing has to be issued.").format(work_order)
		)
	return doc


@frappe.whitelist()
def get_material(work_order: str):
	_require_view_permission()
	doc = _order(work_order)
	return {
		"name": doc.name,
		"item": doc.production_item,
		"rows": [
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"uom": r.stock_uom,
				"needed": flt(r.required_qty),
				"left": max(flt(r.required_qty) - flt(r.transferred_qty), 0),
			}
			for r in doc.required_items
		],
	}


@frappe.whitelist(methods=["POST"])
def issue(work_order: str, lines: str | list):
	"""One Material Transfer for Manufacture of the scanned lines [{item_code, qty, warehouse, serial_no, batch_no}]."""
	lines, doc = frappe.parse_json(lines), _order(work_order)
	if not lines:
		frappe.throw(_("Nothing scanned yet."))
	sources = list({line["warehouse"] for line in lines})
	from warehouse_management.warehouse_rules import location_of

	levels = [location_of(w) or w for w in sources]
	if set(levels) - set(_where_enabled(levels, lambda s: cint(s.get("enable_production_issue")))):
		frappe.throw(_("Issue to Production is not enabled in WMS Settings."), frappe.PermissionError)
	left = {r["item_code"]: r["left"] for r in get_material(work_order)["rows"]}
	for line in lines:
		if line["item_code"] not in left:
			frappe.throw(_("{0} is not needed for {1}.").format(line["item_code"], work_order))
		left[line["item_code"]] -= flt(line["qty"])
		if left[line["item_code"]] < -0.001:
			frappe.throw(_("More {0} than {1} still needs.").format(line["item_code"], work_order))
	needed = {r.item_code: flt(r.required_qty) for r in doc.required_items if flt(r.required_qty)}
	# how many of the product all the material that is there by then is enough for, less what it already was
	ready = min((needed[i] - max(left[i], 0)) / needed[i] for i in needed) * flt(doc.qty)
	entry = frappe.get_doc(
		doctype="Stock Entry",
		stock_entry_type="Material Transfer for Manufacture",
		purpose="Material Transfer for Manufacture",
		work_order=doc.name,
		company=doc.company,
		bom_no=doc.bom_no,
		from_bom=0,
		fg_completed_qty=max(ready - flt(doc.material_transferred_for_manufacturing), 0),
		items=[
			{
				"item_code": line["item_code"],
				"qty": flt(line["qty"]),
				"s_warehouse": line["warehouse"],
				"t_warehouse": doc.wip_warehouse,
				"use_serial_batch_fields": 1,
				"serial_no": line.get("serial_no"),
				"batch_no": line.get("batch_no"),
			}
			for line in lines
		],
	)
	entry.insert()
	entry.submit()
	return entry.name
