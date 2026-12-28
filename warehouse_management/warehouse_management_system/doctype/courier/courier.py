# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from warehouse_management.api.couriers import TRACKING


class Courier(Document):
	def validate(self):
		if self.tracking_url and (
			"{0}" not in self.tracking_url or not self.tracking_url.startswith(("https://", "http://"))
		):
			frappe.throw(_("The tracking page must start with https:// and have {0} in it.").format("{0}"))
		numbers = list(dict.fromkeys((self.numbers or "").split()))
		if wrong := next((n for n in numbers if not TRACKING.fullmatch(n)), None):
			frappe.throw(_("{0} cannot be a tracking number.").format(frappe.bold(wrong)))
		self.numbers = "\n".join(numbers)
