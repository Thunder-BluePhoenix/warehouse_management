# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.planning import slotting


def execute(filters=None):
	return [
		{"fieldname": "item_code", "label": _("Item"), "fieldtype": "Link", "width": 150, "options": "Item"},
		{"fieldname": "item_name", "label": _("Item Name"), "fieldtype": "Data", "width": 170},
		{"fieldname": "picks", "label": _("Times Picked"), "fieldtype": "Int", "width": 110},
		{
			"fieldname": "warehouse",
			"label": _("Stands On"),
			"fieldtype": "Link",
			"width": 160,
			"options": "Warehouse",
		},
		{"fieldname": "metres", "label": _("Metres Away"), "fieldtype": "Float", "width": 110},
		{
			"fieldname": "target",
			"label": _("Better On"),
			"fieldtype": "Link",
			"width": 160,
			"options": "Warehouse",
		},
		{"fieldname": "target_metres", "label": _("Metres Away There"), "fieldtype": "Float", "width": 140},
		{"fieldname": "saved", "label": _("Metres Saved"), "fieldtype": "Float", "width": 110},
		{"fieldname": "how", "label": _("How"), "fieldtype": "Data", "width": 260},
	], slotting(frappe._dict(filters or {}))
