# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.desk.form import assign_to
from frappe.model.document import Document
from frappe.utils import add_days, cint, now_datetime, nowdate

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for
from warehouse_management.warehouse_rules import floor_of, queue_floor_refresh

RECEIPTS = ("Purchase Receipt", "Gate Entry")  # what damaged goods can have come with


class WarehouseProblem(Document):
	"""Something wrong at a place in the warehouse (a pin on the map until it is fixed), or goods that arrived
	damaged. The photos are its attachments; whoever it is assigned to gets an ERPNext assignment."""

	def before_insert(self):
		from warehouse_management.api.problems import default_assignee

		if self.reference_name:
			self._read_receipt()
		if self.location:
			frappe.has_permission("Warehouse", "read", self.location, throw=True)
			self.company = frappe.db.get_value("Warehouse", self.location, "company")
		elif not self.reference_name:
			frappe.throw(_("Choose where the problem is."))
		settings = settings_for(self.location)
		if not cint(settings.get("enable_damage_photos" if self.reference_name else "enable_problem_pins")):
			frappe.throw(_("This is not enabled in WMS Settings here."), frappe.PermissionError)
		self.assigned_to = self.assigned_to or default_assignee(self.location)
		self.due_date = self.due_date or add_days(nowdate(), cint(settings.problem_due_days) or 3)

	def _read_receipt(self):
		if self.reference_doctype not in RECEIPTS:
			frappe.throw(_("Damaged goods are reported on a Purchase Receipt or a Gate Entry."))
		receipt = frappe.get_doc(self.reference_doctype, self.reference_name)
		receipt.check_permission("read")
		self.company = receipt.company
		if self.reference_doctype == "Gate Entry":
			self.update({"transporter": receipt.transporter, "vehicle_no": receipt.reference_no})
			self.item_code = self.item_code or receipt.item_code
		else:
			self.update(
				{
					"supplier": receipt.supplier,
					"transporter": receipt.transporter_name,
					"vehicle_no": receipt.lr_no,
				}
			)

	def validate(self):
		if self.assigned_to and self.has_value_changed("assigned_to"):
			if not frappe.has_permission(self.doctype, "read", user=self.assigned_to):
				frappe.throw(_("{0} may not see Warehouse Problems.").format(self.assigned_to))
		if self.status != "Fixed":
			self.fixed_by = self.fixed_on = None
		elif not self.fixed_on:
			self.fixed_by, self.fixed_on = frappe.session.user, now_datetime()

	def on_update(self):
		before = self.get_doc_before_save()
		if not before or (before.status, before.assigned_to) != (self.status, self.assigned_to):
			assign_to.close_all_assignments(self.doctype, self.name, ignore_permissions=True)
			if self.status == "Open" and self.assigned_to:
				text = f"{self.problem_type}, {self.location or self.reference_name}"
				if self.description:
					text += f": {self.description}"
				assign_to.add(
					{
						"assign_to": [self.assigned_to],
						"doctype": self.doctype,
						"name": self.name,
						"date": self.due_date,
						"description": frappe.utils.escape_html(text),
					}
				)
		self._refresh_map()

	def on_trash(self):
		# Frappe keeps the assignments of a deleted document
		frappe.db.delete("ToDo", {"reference_type": self.doctype, "reference_name": self.name})
		self._refresh_map()

	def _refresh_map(self):
		if self.location:
			queue_floor_refresh(floor_of(self.location))
