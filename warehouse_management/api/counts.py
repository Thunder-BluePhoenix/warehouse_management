"""Suggested cycle counts: which levels to count next, for the Count task in WMS Scan.

A level is due after Count Every (Days). One that is busy, or whose last count did not match, is due three times as
often. Off until Enable Suggested Counts is ticked in the WMS Settings the level follows."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, now_datetime, nowdate

from warehouse_management.api.insights import (
	_level_of,
	_stocked,
	_where_enabled,
	count_rows,
	last_counted,
	latest_counts,
	movements,
)
from warehouse_management.api.warehouse_3d import (
	_floor_bounds,
	_locate,
	_require_view_permission,
	settings_for_name,
)
from warehouse_management.warehouse_management_system.doctype.cycle_count.cycle_count import differs
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	settings_for,
	settings_names,
)

OFTEN = 3  # busy levels and levels with a difference are counted this many times as often
BUSY_SHARE = 5  # the busiest fifth of the levels that moved at all


def _enabled(levels):
	return _where_enabled(levels, lambda s: cint(s.get("enable_count_suggestions")))


@frappe.whitelist()
def suggest_counts(warehouse: str | None = None):
	"""The levels to count next under `warehouse` (else everywhere), the most urgent first."""
	_require_view_permission()
	frappe.has_permission("Cycle Count", "create", throw=True)
	filters = {"wt_warehouse_type": "Level", "disabled": 0}
	if warehouse:
		frappe.has_permission("Warehouse", "read", warehouse, throw=True)
		b = _floor_bounds(warehouse)
		filters.update(lft=[">=", b.lft], rgt=["<=", b.rgt])
	levels = _enabled(frappe.get_list("Warehouse", filters=filters, pluck="name", limit_page_length=0))
	if not levels:
		frappe.throw(_("Suggested counts are not enabled in WMS Settings here."), frappe.PermissionError)

	settings = settings_for(warehouse)
	level_of = _level_of(levels)
	stocked = {level_of[w] for w in _stocked(level_of)}
	names = settings_names(list(stocked))
	every = {lv: cint(settings_for_name(names[lv]).count_overdue_days) or 90 for lv in stocked}
	days = cint(settings.traffic_days) or 30
	moves = movements(level_of, days)
	ranked = sorted((n for lv, n in moves.items() if lv in stocked), reverse=True)
	busy = ranked[(len(ranked) - 1) // BUSY_SHARE] if ranked else 0
	# older counts need no closer look: those levels are due anyway
	recent = latest_counts(stocked, add_days(now_datetime(), -max(every.values(), default=0)))
	wrong = {lv for lv, rows in count_rows(recent, level_of).items() if any(differs(r) for r in rows)}
	approver = frappe.has_permission("Cycle Count", "submit")

	due = []
	for lv, counted in last_counted(stocked).items():
		if lv in recent and not recent[lv].docstatus:
			continue  # being counted, or waiting for approval
		n = moves.get(lv, 0)
		often = lv in wrong or (n and n >= busy)
		limit = max(every[lv] // OFTEN, 1) if often else every[lv]
		age = date_diff(nowdate(), counted) if counted else None
		if age is not None and age < limit:
			continue
		if age is None:
			reason = _("Never counted")
		elif lv in wrong and approver:  # a counter must not learn it: the count is blind
			reason = _("The last count did not match")
		else:
			reason = _("Counted {0} days ago").format(age)
		if n and n >= busy:
			reason += " · " + _("{0} movements in {1} days").format(n, days)
		due.append((lv not in wrong, age is not None, -(age or 0) / limit, -n, lv, reason))
	due.sort()
	rows = due[: cint(settings.suggested_counts) or 10]
	where = _locate([r[4] for r in rows])
	labels = dict(
		frappe.get_all(
			"Warehouse",
			{"name": ["in", [r[4] for r in rows] or [""]]},
			["name", "warehouse_name"],
			as_list=True,
		)
	)
	return {
		"total": len(due),
		"rows": [
			{
				"location": lv,
				"label": labels[lv],
				"path": [
					p
					for p in (where[lv]["floor_name"], *where[lv]["zone_path"], where[lv]["slot_label"])
					if p
				],
				"reason": reason,
			}
			for *_rank, lv, reason in rows
		],
	}


@frappe.whitelist(methods=["POST"])
def start_count(location: str):
	"""Start the Cycle Count of one suggested level; the user's own permissions apply."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", location, throw=True)
	# locked: of two people who press Start together, the second waits here and then finds the first one's count
	level = frappe.db.get_value(
		"Warehouse", location, ["company", "wt_warehouse_type"], as_dict=True, for_update=True
	)
	if not level or level.wt_warehouse_type != "Level" or not _enabled([location]):
		frappe.throw(_("Suggested counts are not enabled in WMS Settings here."), frappe.PermissionError)
	covering = latest_counts([location], now_datetime()).get(location)
	already = (covering and not covering.docstatus and covering.name) or frappe.db.get_value(
		"Cycle Count", {"location": location, "docstatus": 0}, "name", for_update=True
	)
	if already:
		frappe.throw(_("{0} is already on {1}.").format(location, already))
	return frappe.get_doc(doctype="Cycle Count", company=level.company, location=location).insert().name
