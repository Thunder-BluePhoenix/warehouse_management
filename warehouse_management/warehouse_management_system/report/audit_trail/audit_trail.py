# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from warehouse_management.api.audit import entries


def execute(filters=None):
	columns = [
		("seq", _("No"), "Int", 70),
		("at", _("At"), "Datetime", 160),
		("user", _("User"), "Data", 180),
		("action", _("Action"), "Data", 120),
		("document_type", _("Document Type"), "Data", 130),
		("document", _("Document"), "Dynamic Link", 190),
		("warehouse", _("Warehouse"), "Data", 160),
		("what", _("What"), "Data", 420),
		("reason", _("Reason"), "Data", 200),
		("signed", _("Signed"), "Data", 70),
	]
	return [
		{
			"fieldname": name,
			"label": label,
			"fieldtype": kind,
			"width": width,
			**({"options": "document_type"} if kind == "Dynamic Link" else {}),
		}
		for name, label, kind, width in columns
	], entries(frappe._dict(filters or {}))
