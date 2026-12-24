# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint

from warehouse_management.api.yard import vehicles
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def execute(filters=None):
	filters = frappe._dict(filters or {})
	rows = vehicles(filters)
	columns = [
		("serial_no", _("Serial No (VIN)"), "Link", "Serial No", 180),
		("registration_no", _("Registration"), "Data", None, 120),
		("item_name", _("Item"), "Data", None, 160),
		("status", _("Status"), "Data", None, 100),
		("status_days", _("Days in Status"), "Int", None, 110),
		("days", _("Days in Yard"), "Int", None, 110),
		("bay", _("Bay"), "Link", "Warehouse", 200),
		("key_place", _("Key Hangs At"), "Data", None, 110),
		("belongs_to", _("Belongs To"), "Link", "Customer", 140),
		("note", _("Note"), "Data", None, 200),
	]
	for r in rows:
		long = cint(settings_for(r.bay).get("yard_long_days")) if r.days else 0
		r.too_long = 1 if long and r.days > long else 0
	return [
		{"fieldname": f, "label": label, "fieldtype": kind, "options": options, "width": width}
		for f, label, kind, options, width in columns
	], rows
