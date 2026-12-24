# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for
from warehouse_management.warehouse_rules import validate_location


class LevelBooking(Document):
	"""Rack space kept free for goods that are on their way. It ends by itself at `until`."""

	def before_insert(self):
		settings = settings_for(self.location)
		if not cint(settings.get("enable_bookings")):
			frappe.throw(_("Booking levels is not enabled in WMS Settings here."), frappe.PermissionError)
		if not self.until:
			self.until = add_to_date(now_datetime(), hours=flt(settings.booking_hours) or 24)

	def validate(self):
		if self.status != "Booked":
			return
		self.company = frappe.db.get_value("Warehouse", self.location, "company")
		validate_location(self.location, self.company)
		if get_datetime(self.until) <= now_datetime():
			frappe.throw(_("A booking has to end in the future."))
		# lock the level, so two people cannot book it at the same moment
		frappe.db.get_value("Warehouse", self.location, "name", for_update=True)
		other = frappe.db.get_value(
			"Level Booking",
			{
				"location": self.location,
				"status": "Booked",
				"until": [">", now_datetime()],
				"name": ["!=", self.name or ""],
			},
		)
		if other:
			frappe.throw(_("{0} is already booked ({1}).").format(self.location, other), title=_("Booked"))
