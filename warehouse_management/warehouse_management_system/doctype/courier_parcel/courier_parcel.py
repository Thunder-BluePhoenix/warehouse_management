# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from warehouse_management.api.couriers import TRACKING


class CourierParcel(Document):
	def validate(self):
		self.tracking_no = (self.tracking_no or "").strip()
		if not TRACKING.fullmatch(self.tracking_no):
			frappe.throw(_("{0} cannot be a tracking number.").format(frappe.bold(self.tracking_no)))
		if self.status != "Cancelled" and frappe.db.exists(
			"Courier Parcel",
			{"tracking_no": self.tracking_no, "status": ["!=", "Cancelled"], "name": ["!=", self.name]},
		):
			frappe.throw(_("Tracking No {0} is on another parcel.").format(self.tracking_no))
		before = self.get_doc_before_save()
		if before and before.status == "Cancelled":
			frappe.throw(_("This label was cancelled. Make a new one."))
