"""Tools and rental units: serial-numbered equipment that is lent to somebody and comes back."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, getdate, now_datetime, nowdate

from warehouse_management.api.scan import post_transfer
from warehouse_management.api.warehouse_3d import _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _require(warehouse):
	settings = settings_for(warehouse)
	if not cint(settings.get("enable_tool_store")):
		frappe.throw(_("The tool store is not enabled in WMS Settings here."), frappe.PermissionError)
	if not settings.loan_warehouse:
		frappe.throw(_("Set the Out on Loan warehouse in WMS Settings first."))
	return settings


@frappe.whitelist()
def get_loans():
	"""What is out, the most overdue first."""
	_require_view_permission()
	if not frappe.db.exists("WMS Settings", {"enable_tool_store": 1}):
		frappe.throw(_("The tool store is not enabled in WMS Settings."), frappe.PermissionError)
	rows = frappe.get_list(
		"Tool Loan",
		filters={"status": "Out"},
		fields=[
			"name",
			"serial_no",
			"item_code",
			"item_name",
			"borrower_type",
			"borrower",
			"due_on",
			"from_level",
		],
		order_by="due_on",
		limit_page_length=200,
	)
	for r in rows:
		r.overdue = max(date_diff(nowdate(), r.due_on), 0) if r.due_on else 0
	return rows


@frappe.whitelist(methods=["POST"])
def lend(serial_no: str, borrower_type: str, borrower: str, days: int = 0):
	serial = frappe.db.get_value(
		"Serial No", serial_no, ["name", "item_code", "warehouse"], as_dict=True, for_update=True
	)
	if not serial:
		frappe.throw(_("Serial No {0} not found.").format(serial_no))
	if out := frappe.db.get_value("Tool Loan", {"serial_no": serial_no, "status": "Out"}, "borrower"):
		frappe.throw(_("{0} is already out, with {1}.").format(serial_no, out))
	if not serial.warehouse:
		frappe.throw(_("{0} is not in stock.").format(serial_no))
	settings = _require(serial.warehouse)
	loan = frappe.get_doc(
		doctype="Tool Loan",
		serial_no=serial_no,
		item_code=serial.item_code,
		borrower_type=borrower_type,
		borrower=borrower,
		taken_on=now_datetime(),
		due_on=add_days(nowdate(), cint(days) or cint(settings.loan_days) or 7),
		from_level=serial.warehouse,
	)
	loan.insert()
	loan.db_set(
		"out_entry",
		post_transfer(
			serial.warehouse,
			[{"item_code": serial.item_code, "qty": 1, "serial_no": serial_no}],
			_("Lent to {0} ({1})").format(borrower, loan.name),
			to=settings.loan_warehouse,
		),
	)
	return loan.name


@frappe.whitelist(methods=["POST"])
def take_back(serial_no: str, level: str):
	"""It is back: put it on `level`."""
	name = frappe.db.get_value(
		"Tool Loan", {"serial_no": serial_no, "status": "Out"}, "name", for_update=True
	)
	if not name:
		frappe.throw(_("{0} is not out on loan.").format(serial_no))
	loan = frappe.get_doc("Tool Loan", name)
	loan.check_permission("write")
	where = frappe.db.get_value("Serial No", serial_no, "warehouse")
	loan.return_entry = post_transfer(
		where,
		[{"item_code": loan.item_code, "qty": 1, "serial_no": serial_no, "target": level}],
		_("Returned by {0} ({1})").format(loan.borrower, loan.name),
	)
	loan.returned_on, loan.status = now_datetime(), "Returned"
	loan.save()
	return {"name": loan.name, "late": max(date_diff(getdate(), loan.due_on), 0) if loan.due_on else 0}
