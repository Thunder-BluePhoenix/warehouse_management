# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_to_date, cint, format_datetime, get_datetime

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
)


class DockAppointment(Document):
	def validate(self):
		settings = settings_for(self.warehouse)
		if self.is_new() and not cint(settings.get("enable_dock_appointments")):
			frappe.throw(_("Dock appointments are not enabled in WMS Settings."), frappe.PermissionError)
		self.company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		if self.dock not in fieldnames(settings.docks):
			frappe.throw(_("There is no dock {0} in WMS Settings.").format(self.dock))
		self.minutes = cint(self.minutes) or cint(settings.dock_minutes) or 60
		self.ends = add_to_date(get_datetime(self.starts), minutes=self.minutes)
		if self.status in ("Booked", "Arrived"):
			self._must_be_free(settings.name)

	def _must_be_free(self, settings):
		"""One truck per dock at a time. Buildings with the same WMS Settings share its docks."""
		# read with a lock: two people may be booking the same hour
		frappe.db.get_value("WMS Settings", settings, "name", for_update=True)
		for other in frappe.get_all(
			"Dock Appointment",
			{
				"name": ["!=", self.name or ""],
				"dock": self.dock,
				"status": ["in", ["Booked", "Arrived"]],
				"starts": ["<", self.ends],
				"ends": [">", self.starts],
			},
			["name", "warehouse", "starts", "ends"],
		):
			if settings_for(other.warehouse).name == settings:
				frappe.throw(
					_("{0} is taken from {1} to {2} ({3}).").format(
						self.dock,
						format_datetime(other.starts, "HH:mm"),
						format_datetime(other.ends, "HH:mm"),
						other.name,
					),
					title=_("Dock is taken"),
				)


@frappe.whitelist()
def get_events(start: str, end: str, filters: str | list | None = None):
	"""For the calendar: each appointment as dock and party."""
	colors = {"Booked": "blue", "Arrived": "orange", "Done": "green", "Missed": "red"}
	return [
		{
			"name": a.name,
			"starts": a.starts,
			"ends": a.ends,
			"color": colors[a.status],
			"title": " · ".join(
				t for t in (a.dock, a.supplier or a.customer or a.transporter, a.vehicle_no) if t
			),
		}
		for a in frappe.get_list(
			"Dock Appointment",
			filters=[*(frappe.parse_json(filters) or []), ["starts", "<", end], ["ends", ">", start]],
			fields=[
				"name",
				"dock",
				"starts",
				"ends",
				"status",
				"supplier",
				"customer",
				"transporter",
				"vehicle_no",
			],
			limit_page_length=0,
		)
	]
