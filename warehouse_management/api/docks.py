"""Who comes to which dock, and when."""

import frappe
from frappe import _
from frappe.utils import add_days, format_datetime, get_datetime, now_datetime, nowdate

from warehouse_management.api.warehouse_3d import _floor_bounds, _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
)

LATE = 15  # minutes


@frappe.whitelist()
def get_docks(warehouse: str):
	"""The docks to choose from at a warehouse."""
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	settings = settings_for(warehouse)
	return fieldnames(settings.docks) if settings.get("enable_dock_appointments") else []


@frappe.whitelist()
def get_appointments(warehouse: str):
	"""Today's and tomorrow's appointments of the building `warehouse` is in, or of everything below it."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	if not settings_for(warehouse).get("enable_dock_appointments"):
		frappe.throw(_("Dock appointments are not enabled in WMS Settings."), frappe.PermissionError)
	b = _floor_bounds(warehouse)
	around = frappe.get_all("Warehouse", {"lft": ["<=", b.lft], "rgt": [">=", b.rgt]}, pluck="name")
	below = frappe.get_all("Warehouse", {"lft": [">=", b.lft], "rgt": ["<=", b.rgt]}, pluck="name")
	rows, now = [], now_datetime()
	for a in frappe.get_list(
		"Dock Appointment",
		filters={
			"warehouse": ["in", [*around, *below]],
			"starts": ["between", [nowdate(), get_datetime(add_days(nowdate(), 2))]],
			"status": ["in", ["Booked", "Arrived"]],
		},
		fields=[
			"name",
			"dock",
			"starts",
			"direction",
			"supplier",
			"customer",
			"transporter",
			"vehicle_no",
			"status",
		],
		order_by="starts",
		limit_page_length=0,
	):
		late = a.status == "Booked" and (now - a.starts).total_seconds() / 60 > LATE
		rows.append(
			{
				"title": f"{format_datetime(a.starts, 'EEE HH:mm')} · {a.dock}",
				"text": " · ".join(
					str(t)
					for t in (
						_(a.direction),
						a.supplier or a.customer or a.transporter,
						a.vehicle_no,
						_("late") if late else _(a.status),
					)
					if t
				),
				"bad": int(late),
				"link": f"/app/dock-appointment/{a.name}",
			}
		)
	return {"rows": rows, "none": _("Nobody is expected today or tomorrow."), "new": "Dock Appointment"}


def follow_gate(gate_entry, arrived):
	"""A Gate Entry with an appointment: in is Arrived, out is Done; cancelling it puts the appointment back."""
	if not gate_entry.get("dock_appointment"):
		return
	before, after = ("Booked", "Arrived") if gate_entry.entry_type == "In" else ("Arrived", "Done")
	frappe.db.set_value(
		"Dock Appointment", gate_entry.dock_appointment, "status", after if arrived else before
	)
