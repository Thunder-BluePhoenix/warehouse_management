# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class SalesChannel(Document):
	def validate(self):
		from warehouse_management.api.channels import SHOP

		# its orders are made with the rights of that user
		if self.order_user != frappe.session.user and "System Manager" not in frappe.get_roles():
			frappe.throw(
				_("Only a System Manager may let orders be made by somebody else."), frappe.PermissionError
			)
		if self.channel_type == "Shopify":
			self.shop_domain = (self.shop_domain or "").strip().lower()
			if not SHOP.fullmatch(self.shop_domain):
				frappe.throw(_("The shop domain must end in .myshopify.com."))
			other = {"shop_domain": self.shop_domain, "name": ["!=", self.name]}
			if frappe.db.exists("Sales Channel", other):
				frappe.throw(_("There is a Sales Channel for {0} already.").format(self.shop_domain))
		else:
			self.shop_domain, self.push_stock = None, 0
		if self.enabled and not self.get("secret"):
			frappe.throw(_("Enter the Signing Secret before you enable the channel."))
		if frappe.db.get_value("Warehouse", self.order_warehouse, "is_group"):
			frappe.throw(
				_("{0} is a group. Orders need a warehouse that holds stock.").format(self.order_warehouse)
			)
