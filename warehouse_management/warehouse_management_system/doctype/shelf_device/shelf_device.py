# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class ShelfDevice(Document):
	def validate(self):
		# what it reports is recorded with the rights of that user
		if self.acts_as != frappe.session.user and "System Manager" not in frappe.get_roles():
			frappe.throw(
				_("Only a System Manager may let a device act as somebody else."), frappe.PermissionError
			)
		if self.enabled and not self.get("secret"):
			frappe.throw(_("Enter the Signing Secret before you enable the device."))
		if (
			self.enabled
			and self.kind == "Exit Gate"
			and not cint(settings_for(self.location).enable_problem_pins)
		):
			frappe.throw(
				_("An Exit Gate reports a Warehouse Problem: tick Enable Problem Pins in WMS Settings first.")
			)
