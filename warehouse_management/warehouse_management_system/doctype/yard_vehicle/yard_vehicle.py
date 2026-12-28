# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from warehouse_management.api.yard import plate, statuses
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class YardVehicle(Document):
	def validate(self):
		self.registration_no = plate(self.registration_no) or None
		if self.registration_no and (
			other := frappe.db.get_value(
				"Yard Vehicle", {"registration_no": self.registration_no, "name": ["!=", self.name]}
			)
		):
			frappe.throw(_("Registration {0} belongs to {1}.").format(self.registration_no, other))
		if self.has_value_changed("status"):
			allowed = statuses(settings_for(frappe.db.get_value("Serial No", self.serial_no, "warehouse")))
			if self.status and self.status not in allowed:
				frappe.throw(_("The status must be one of: {0}.").format(", ".join(allowed)))
			self.status_since = now_datetime() if self.status else None
