"""Goods that wait for inspection. An inspection level is a level with ERPNext's own Is Rejected Warehouse ticked, so Pick
Lists pass it by; what is added here is that nothing else may take stock from it either, until somebody accepts it.

Off until Enable Quarantine is ticked in the WMS Settings the level follows. Accepting is moving the goods away: with
the Move dialog on the map, or with any Stock Entry."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, nowdate

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.space import Shelves, _levels, located
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def waiting_at(warehouses):
	"""{warehouse: the inspection level it is, or stands on (a tote)}, where quarantine is enabled."""
	from warehouse_management.warehouse_rules import location_of

	level_of = {w: location_of(w) for w in warehouses if w}
	levels = frappe.get_all(
		"Warehouse",
		{
			"name": ["in", [lv for lv in level_of.values() if lv] or [""]],
			"is_rejected_warehouse": 1,
			"wt_warehouse_type": "Level",
		},
		pluck="name",
	)
	on = _where_enabled(levels, lambda s: cint(s.get("enable_quarantine")))
	return {w: lv for w, lv in level_of.items() if lv in on}


def guard(doc, method=None):
	"""before_submit of Stock Entry, Delivery Note and Sales Invoice: may this take stock out of inspection?"""
	if doc.doctype == "Sales Invoice" and not doc.get("update_stock"):
		return
	selling = doc.doctype != "Stock Entry"
	rows = [r for r in doc.get("items") or [] if r.get("warehouse" if selling else "s_warehouse")]
	if selling:  # a product bundle is taken from its parts
		rows += [r for r in doc.get("packed_items") or [] if r.get("warehouse")]
		if doc.get("is_return"):
			return
	field = "warehouse" if selling else "s_warehouse"
	waiting = waiting_at({r.get(field) for r in rows})
	if not waiting:
		return
	still = waiting_at({r.get("t_warehouse") for r in rows}) if not selling else {}
	for r in rows:
		level = waiting.get(r.get(field))
		if (
			not level or r.get("t_warehouse") in still
		):  # from one inspection level to another: it keeps waiting
			continue
		if selling:
			frappe.throw(
				_("Row {0}: {1} on {2} waits for inspection and cannot be shipped.").format(
					r.idx, r.item_code, level
				),
				title=_("In quarantine"),
			)
		# scrapping what failed needs no accepted inspection
		may_release(level, r.item_code, r.get("batch_no"), scrap=doc.purpose == "Material Issue")


def released_from(entry):
	"""The inspection levels a Stock Entry takes goods out of."""
	rows = [r for r in entry.get("items") or [] if r.get("s_warehouse")]
	waiting = waiting_at({r.s_warehouse for r in rows})
	still = waiting_at({r.t_warehouse for r in rows}) if waiting else {}
	return list(
		{waiting[r.s_warehouse] for r in rows if r.s_warehouse in waiting and r.t_warehouse not in still}
	)


def may_release(level, item_code, batch_no=None, scrap=False):
	settings = settings_for(level)
	if settings.quarantine_role and settings.quarantine_role not in frappe.get_roles():
		frappe.throw(
			_("{0} on {1} waits for inspection. Only the role {2} may release it.").format(
				item_code, level, settings.quarantine_role
			),
			frappe.PermissionError,
			title=_("In quarantine"),
		)
	if scrap or not cint(settings.quarantine_needs_inspection):
		return
	last = frappe.get_all(
		"Quality Inspection",
		{"item_code": item_code, "docstatus": 1, **({"batch_no": batch_no} if batch_no else {})},
		["name", "status"],
		order_by="report_date desc, creation desc",
		limit=1,
	)
	if not last or last[0].status != "Accepted":
		frappe.throw(
			_("{0} on {1} has no accepted Quality Inspection yet.").format(item_code, level),
			title=_("In quarantine"),
		)


def release_tote(tote_warehouse, target):
	"""Moving a tote off an inspection level releases what is in it."""
	level = waiting_at({tote_warehouse}).get(tote_warehouse)
	if not level or waiting_at({target}):
		return
	inside = frappe.get_all("Bin", {"warehouse": tote_warehouse, "actual_qty": [">", 0]}, pluck="item_code")
	settings = settings_for(level)
	if inside and cint(settings.get("enable_audit_trail")) and cint(settings.get("sign_release")):
		frappe.throw(
			_(
				"Releasing goods from {0} needs a signature. Take them out of the tote with a Stock Entry."
			).format(level),
			title=_("Signature needed"),
		)
	for item in inside:
		may_release(level, item)


def follow_level(tote_warehouse, level):
	"""A tote on an inspection level is passed by Pick Lists too, and no longer once it has left."""
	waits = cint(bool(waiting_at({level})))
	if cint(frappe.db.get_value("Warehouse", tote_warehouse, "is_rejected_warehouse")) != waits:
		frappe.db.set_value("Warehouse", tote_warehouse, "is_rejected_warehouse", waits)


@frappe.whitelist()
def get_waiting(warehouse: str):
	"""What waits for inspection under `warehouse`, the longest wait first."""
	levels = _levels(warehouse, "enable_quarantine")
	shelves = Shelves(levels)
	wait = {w: lv for w, lv in shelves.level_of.items() if lv in shelves.rejected}
	rows = frappe.db.sql(
		"""
		SELECT b.warehouse, b.item_code, i.item_name, i.stock_uom, b.actual_qty,
			(SELECT MAX(s.posting_date) FROM `tabStock Ledger Entry` s WHERE s.item_code = b.item_code
				AND s.warehouse = b.warehouse AND s.actual_qty > 0 AND s.is_cancelled = 0) AS since
		FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(whs)s AND b.actual_qty > 0
	""",
		{"whs": tuple(wait) or ("",)},
		as_dict=True,
	)
	out = []
	for r in sorted(rows, key=lambda r: (str(r.since), r.item_code)):
		days = date_diff(nowdate(), r.since) if r.since else 0
		on_level = r.warehouse == wait[r.warehouse]
		out.append(
			{
				"title": f"{flt(r.actual_qty):g} {r.stock_uom} {r.item_name}",
				"text": _("since today") if not days else _("for {0} days").format(days),
				"warehouse": wait[r.warehouse],
				# what is in a tote is released with its tote
				"move": {"item_code": r.item_code, "item_name": r.item_name} if on_level else None,
			}
		)
	return {
		"rows": located(out),
		"act": _("Release to…"),
		"none": _("Nothing waits for inspection. Tick Is Rejected Warehouse on a level to use it for that."),
		"legend": [{"color": "#f59e0b", "label": _("Waits for inspection")}],
		"levels": {r["warehouse"]: [0, r["text"]] for r in out},
	}
