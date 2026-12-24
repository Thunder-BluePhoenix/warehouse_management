# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class WMSAuditEntry(Document):
	"""Written once by api/audit.py, and never changed or deleted, by nobody. What somebody does in the database itself
	cannot be stopped here, but it breaks the chain of checksums."""

	def validate(self):
		if not self.is_new() or not self.flags.by_the_trail:
			frappe.throw(_("An audit entry cannot be written or changed by hand."), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(_("An audit entry cannot be deleted."), frappe.PermissionError)

	def before_rename(self, *args):
		frappe.throw(_("An audit entry cannot be renamed."), frappe.PermissionError)
