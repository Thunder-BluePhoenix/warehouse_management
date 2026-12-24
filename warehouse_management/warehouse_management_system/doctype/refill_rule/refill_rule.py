# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from warehouse_management.warehouse_rules import validate_location


class RefillRule(Document):
	"""A picking level for an item: refilled from other levels when it falls to `min_qty`, up to `max_qty`.
	The list of moves is worked out live in api/refill.py."""

	def validate(self):
		validate_location(self.warehouse, None)
		if not frappe.get_cached_value("Item", self.item_code, "is_stock_item"):
			frappe.throw(_("{0} is not a stock item.").format(self.item_code))
		if flt(self.max_qty) <= flt(self.min_qty):
			frappe.throw(_("Fill Up To must be more than Refill At."))
		if frappe.get_cached_value("UOM", self.stock_uom, "must_be_whole_number") and (
			cint(self.max_qty) != flt(self.max_qty)
		):
			frappe.throw(_("Fill Up To must be a whole number of {0}.").format(self.stock_uom))
		other = frappe.db.exists(
			"Refill Rule",
			{"item_code": self.item_code, "warehouse": self.warehouse, "name": ["!=", self.name]},
		)
		if other:
			frappe.throw(
				_("{0} already has a Refill Rule at {1}.").format(self.item_code, self.warehouse),
				frappe.DuplicateEntryError,
			)
