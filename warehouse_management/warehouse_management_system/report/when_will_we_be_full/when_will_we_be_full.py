# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.planning import forecast


def execute(filters=None):
	return [
		{
			"fieldname": "warehouse",
			"label": _("Floor"),
			"fieldtype": "Link",
			"width": 220,
			"options": "Warehouse",
		},
		{"fieldname": "uom", "label": _("UOM"), "fieldtype": "Link", "width": 80, "options": "UOM"},
		{"fieldname": "qty", "label": _("In Stock"), "fieldtype": "Float", "width": 100},
		{"fieldname": "capacity", "label": _("Capacity"), "fieldtype": "Float", "width": 100},
		{"fieldname": "used", "label": _("Used (%)"), "fieldtype": "Percent", "width": 90},
		{"fieldname": "per_week", "label": _("Change a Week"), "fieldtype": "Float", "width": 120},
		{"fieldname": "days_left", "label": _("Days Left"), "fieldtype": "Int", "width": 90},
		{"fieldname": "full_on", "label": _("Full On"), "fieldtype": "Date", "width": 110},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 120},
	], forecast(frappe._dict(filters or {}))
