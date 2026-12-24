# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.planning import scorecard


def execute(filters=None):
	return [
		{"fieldname": "party_type", "label": _("Type"), "fieldtype": "Data", "width": 110},
		{"fieldname": "party", "label": _("Name"), "fieldtype": "Link", "width": 200, "options": "Supplier"},
		{"fieldname": "deliveries", "label": _("Deliveries"), "fieldtype": "Int", "width": 100},
		{"fieldname": "late", "label": _("Late"), "fieldtype": "Int", "width": 80},
		{"fieldname": "short", "label": _("Order Lines Short"), "fieldtype": "Int", "width": 140},
		{"fieldname": "rejected", "label": _("With Rejected Goods"), "fieldtype": "Int", "width": 160},
		{"fieldname": "damaged", "label": _("Damage Reports"), "fieldtype": "Int", "width": 130},
		{"fieldname": "score", "label": _("Score (%)"), "fieldtype": "Percent", "width": 100},
	], scorecard(frappe._dict(filters or {}))
