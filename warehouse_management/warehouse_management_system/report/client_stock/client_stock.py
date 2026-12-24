# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.clients import stock_report


def execute(filters=None):
	return [
		{
			"fieldname": "customer",
			"label": _("Client"),
			"fieldtype": "Link",
			"width": 180,
			"options": "Customer",
		},
		{"fieldname": "item_code", "label": _("Item"), "fieldtype": "Link", "width": 150, "options": "Item"},
		{"fieldname": "item_name", "label": _("Item Name"), "fieldtype": "Data", "width": 180},
		{"fieldname": "qty", "label": _("Quantity"), "fieldtype": "Float", "width": 100},
		{"fieldname": "uom", "label": _("UOM"), "fieldtype": "Link", "width": 80, "options": "UOM"},
		{
			"fieldname": "level",
			"label": _("Location"),
			"fieldtype": "Link",
			"width": 200,
			"options": "Warehouse",
		},
	], stock_report(frappe._dict(filters or {}))
