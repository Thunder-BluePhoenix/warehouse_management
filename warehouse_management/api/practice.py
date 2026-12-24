"""Practice mode: new staff learn WMS Scan on the demo warehouse, with codes shown on the screen.

The demo company is a company like any other, so every task runs the real code. Practice only keeps the user inside it: a
scan of anything that is not demo stock is refused. Off until Enable Practice Mode is ticked in the default WMS
Settings; the demo warehouse has to be there (see api/demo.py)."""

import frappe
from frappe import _
from frappe.utils import cint

from warehouse_management.api import scan
from warehouse_management.api.demo import COMPANY, PREFIX, _level
from warehouse_management.api.wave import create_wave
from warehouse_management.labels import wm_qr_svg
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

BUILDING, SOURCE = _level("Demo Building"), _level("Goods In")


def _require():
	if not cint(settings_for().get("enable_practice_mode")):
		frappe.throw(_("Practice Mode is not enabled in the default WMS Settings."), frappe.PermissionError)
	if not frappe.db.exists("Company", COMPANY):
		frappe.throw(_("Ask a System Manager to create the demo warehouse in WMS Settings first."))
	frappe.has_permission("Warehouse", "read", BUILDING, throw=True)


@frappe.whitelist()
def get_practice():
	"""What the scan page needs to practise: where to work and what to scan first."""
	_require()
	bin_ = frappe.get_all(
		"Bin",
		{"warehouse": SOURCE, "actual_qty": [">", 0], "item_code": ["like", f"{PREFIX}%"]},
		pluck="item_code",
		limit=1,
	)
	return {
		"company": COMPANY,
		"building": BUILDING,
		"source": SOURCE,
		"item": bin_[0] if bin_ else None,  # None: everything was put away, the demo has to be made again
		"history_item": f"{PREFIX}BEARING",
		"level": _level("A203"),
		"tote": f"{PREFIX}TOTE-1",
		"tote_levels": [_level("B203"), _level("B204")],
	}


@frappe.whitelist()
def resolve(code: str):
	"""scan.resolve, for demo stock only."""
	_require()
	found = scan.resolve(code)
	demo = (
		found["company"] == COMPANY
		if found["kind"] in ("tote", "location")
		else found["item_code"].startswith(PREFIX)
	)
	if not demo:
		frappe.throw(
			_("{0} is real stock. Practice uses only the codes on the screen.").format(
				frappe.bold(found["code"])
			),
			title=_("Practice"),
		)
	return found


@frappe.whitelist(methods=["POST"])
def start_pick():
	"""A Pick List to practise on: the open one, else a wave of the demo orders."""
	_require()
	open_ = frappe.get_list(
		"Pick List", {"company": COMPANY, "docstatus": 0}, order_by="creation", pluck="name", limit=1
	)
	if open_:
		return open_[0]
	orders = frappe.get_list(
		"Sales Order",
		{"company": COMPANY, "docstatus": 1, "per_picked": ["<", 100], "per_delivered": ["<", 100]},
		pluck="name",
	)
	if not orders:
		frappe.throw(_("Every demo order is picked. Make the demo warehouse again to start over."))
	return create_wave(orders, BUILDING)["pick_list"]


@frappe.whitelist()
def get_qr(code: str):
	"""The code to scan next, as a QR image (SVG)."""
	_require()
	return str(wm_qr_svg(code[:140], 24))
