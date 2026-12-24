# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.planning import cost_of_space


def execute(filters=None):
	return [
		{"fieldname": "item_code", "label": _("Item"), "fieldtype": "Link", "width": 150, "options": "Item"},
		{"fieldname": "item_name", "label": _("Item Name"), "fieldtype": "Data", "width": 170},
		{"fieldname": "area", "label": _("Floor Space (m²)"), "fieldtype": "Float", "width": 120},
		{
			"fieldname": "value",
			"label": _("Stock Value"),
			"fieldtype": "Currency",
			"width": 120,
			"options": "currency",
		},
		{
			"fieldname": "cost",
			"label": _("Space Cost a Month"),
			"fieldtype": "Currency",
			"width": 140,
			"options": "currency",
		},
		{
			"fieldname": "earned",
			"label": _("Earned a Month"),
			"fieldtype": "Currency",
			"width": 130,
			"options": "currency",
		},
		{
			"fieldname": "result",
			"label": _("Left Over"),
			"fieldtype": "Currency",
			"width": 120,
			"options": "currency",
		},
		{
			"fieldname": "currency",
			"label": _("Currency"),
			"fieldtype": "Link",
			"width": 1,
			"options": "Currency",
			"hidden": 1,
		},
	], cost_of_space(frappe._dict(filters or {}))
