# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.planning import space_to_rent


def execute(filters=None):
	return [
		{
			"fieldname": "warehouse",
			"label": _("Area"),
			"fieldtype": "Link",
			"width": 220,
			"options": "Warehouse",
		},
		{"fieldname": "unused", "label": _("Unused Bays"), "fieldtype": "Int", "width": 110},
		{"fieldname": "slots", "label": _("Bays"), "fieldtype": "Int", "width": 80},
		{"fieldname": "area", "label": _("Unused (m²)"), "fieldtype": "Float", "width": 110},
		{"fieldname": "total", "label": _("In All (m²)"), "fieldtype": "Float", "width": 110},
		{
			"fieldname": "rent",
			"label": _("Possible Rent a Month"),
			"fieldtype": "Currency",
			"width": 160,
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
	], space_to_rent(frappe._dict(filters or {}))
