"""The live wall screen: what a TV on the warehouse wall shows, floor after floor.

Read-only, and polled by the page, so it also works where a TV's browser gets no live events. Off until Enable Live Wall
Screen is ticked in the WMS Settings the floor follows."""

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime, nowdate

from warehouse_management.api.insights import (
	_check_expiry,
	_check_overfull,
	_level_of,
	_where_enabled,
	movements,
)
from warehouse_management.api.problems import get_problems
from warehouse_management.api.refill import get_refills
from warehouse_management.api.shop import sales_look, till_places
from warehouse_management.api.warehouse_3d import _floor_bounds, _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

RECENT = 10  # minutes of movements on the first look
MOVES = 30  # newest movements sent per look
ALERTS = 12


def _on(floors):
	return _where_enabled(floors, lambda s: cint(s.get("enable_wall_screen")))


@frappe.whitelist()
def get_floors(warehouse: str | None = None):
	"""The floors the screen goes through: `warehouse` itself, or those under it (everywhere without one)."""
	_require_view_permission()
	filters = {"wt_warehouse_type": "Floor", "disabled": 0}
	if warehouse:
		frappe.has_permission("Warehouse", "read", warehouse, throw=True)
		b = _floor_bounds(warehouse)
		filters.update(lft=[">=", b.lft], rgt=["<=", b.rgt])
	floors = _on(frappe.get_list("Warehouse", filters=filters, order_by="lft", pluck="name", limit=0))
	if not floors:
		frappe.throw(_("The Live Wall Screen is not enabled in WMS Settings here."), frappe.PermissionError)
	return [{"id": f, "seconds": max(cint(settings_for(f).wall_seconds) or 30, 10)} for f in floors]


@frappe.whitelist()
def get_wall(floor: str, since: str | None = None, alerts: int = 0):
	"""What happened on `floor` after `since` (a time this function returned before), its numbers of today, and with
	`alerts` also what needs attention."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", floor, throw=True)
	if not _on([floor]):
		frappe.throw(_("The Live Wall Screen is not enabled in WMS Settings here."), frappe.PermissionError)
	now, b = now_datetime(), _floor_bounds(floor)
	found = {
		w.name: w
		for w in frappe.get_list(
			"Warehouse",
			filters={
				"lft": [">=", b.lft],
				"rgt": ["<=", b.rgt],
				"wt_warehouse_type": "Level",
				"disabled": 0,
			},
			fields=["name", "warehouse_name", "wt_max_weight_kg"],
			limit_page_length=0,
		)
	}
	level_of = _level_of(list(found))
	out = {
		"now": str(now),
		"moves": _moves(found, level_of, get_datetime(since) if since else add_to_date(now, minutes=-RECENT)),
		"moves_today": sum(movements(level_of, 0).values()),
		"picks": _picks(level_of),
	}
	if place := till_places(list(found), "enable_live_sales"):
		start = since or str(add_to_date(now, minutes=-RECENT))
		out["sales"] = sales_look(place, start, floor)
		out["moves"] = sorted(out["moves"] + out["sales"].pop("moves"), key=lambda r: r["at"], reverse=True)[
			:MOVES
		]
	if cint(alerts):
		out["alerts"] = _alerts(floor, found, level_of)
	return out


def _moves(found, level_of, since):
	"""Newest first. A tote that was moved lights up where it left and where it stands now."""
	rows = frappe.get_all(
		"Stock Ledger Entry",
		filters={
			"warehouse": ["in", list(level_of) or [""]],
			"creation": [">", since],
			"is_cancelled": 0,
			"voucher_type": ["!=", "Stock Reconciliation"],
		},
		fields=["warehouse", "item_code", "actual_qty", "stock_uom", "creation"],
		order_by="creation desc",
		limit=MOVES,
	)
	out = [
		{
			"levels": [level_of[r.warehouse]],
			"text": f"{r.item_code} {flt(r.actual_qty):+g} {r.stock_uom}",
			"label": found[level_of[r.warehouse]].warehouse_name,
			"at": str(r.creation),
		}
		for r in rows
	]
	for side in ("from_location", "to_location"):
		for m in frappe.get_all(
			"Storage Bin Movement",
			filters={side: ["in", list(found) or [""]], "creation": [">", since]},
			fields=["storage_bin", side, "creation"],
			order_by="creation desc",
			limit=MOVES,
		):
			arrow = "←" if side == "from_location" else "→"
			out.append(
				{
					"levels": [m[side]],
					"text": f"🧺 {m.storage_bin} {arrow}",
					"label": found[m[side]].warehouse_name,
					"at": str(m.creation),
				}
			)
	return sorted(out, key=lambda r: r["at"], reverse=True)[:MOVES]


def _picks(level_of):
	"""The picks being walked now: how many lists, and how much of them is in the trolley."""
	rows = frappe.get_all(
		"Pick List Item",
		{"warehouse": ["in", list(level_of) or [""]], "docstatus": 0, "parenttype": "Pick List"},
		["parent", "stock_qty", "picked_qty"],
	)
	return {
		"lists": len({r.parent for r in rows}),
		"lines": len(rows),
		"done": sum(flt(r.picked_qty) >= flt(r.stock_qty) for r in rows),
	}


def _alerts(floor, found, level_of):
	settings, out = settings_for(floor), []

	def _name(warehouse):
		return found[warehouse].warehouse_name if warehouse in found else None

	if cint(settings.wall_show_problems) and cint(settings.enable_problem_pins):
		for p in get_problems(floor)[:ALERTS]:
			out.append(
				{
					"kind": "problem",
					"title": p["type"],
					"level": p["location"],
					"label": p["label"],
					"text": p["assigned_to"] or p["description"] or "",
				}
			)
	if cint(settings.wall_show_overfull):
		for r in _check_overfull(list(found), level_of, found)["rows"][:ALERTS]:
			out.append(
				{
					"kind": "overfull",
					"title": _("Over its limit"),
					"level": r["warehouse"],
					"label": _name(r["warehouse"]),
					"text": r["detail"],
				}
			)
	if cint(settings.wall_show_expiry):
		for r in _check_expiry(level_of, cint(settings.expiry_days) or 30)["rows"][:ALERTS]:
			out.append(
				{
					"kind": "expiry",
					"title": r["item_name"] or r["item_code"],
					"level": r["warehouse"],
					"label": _name(r["warehouse"]),
					"text": r["detail"],
				}
			)
	if cint(settings.wall_show_refills) and cint(settings.enable_replenishment):
		if frappe.has_permission("Refill Rule", "read"):
			for m in get_refills(floor)["moves"][:ALERTS]:
				out.append(
					{
						"kind": "refill",
						"title": _("Refill"),
						"level": m["target"],
						"label": _name(m["target"]),
						"text": f"{m['item_code']}: {flt(m['qty']):g}",
					}
				)
	return out
