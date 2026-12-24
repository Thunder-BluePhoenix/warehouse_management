"""What space costs and when it runs out: the figures behind the owner's reports and the bank and insurance report.

Each report has its own checkbox in WMS Settings, off by default. Amounts of money show only to the roles chosen there."""

import erpnext
import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, now_datetime, nowdate

from warehouse_management.api.insights import can_see_value
from warehouse_management.api.route import distance, places
from warehouse_management.api.space import Shelves, _item, _levels, booked
from warehouse_management.api.warehouse_3d import _floor_bounds, _permitted_warehouses
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

MONTH = 30.0


def scope(filters, flag, money=False):
	"""(levels, settings) for a report about the warehouse in its filters."""
	warehouse = (filters or {}).get("warehouse")
	if not warehouse:
		frappe.throw(_("Pick a warehouse."))
	levels, settings = _levels(warehouse, flag), settings_for(warehouse)
	if money and not can_see_value(settings):
		frappe.throw(_("Your role may not see stock value here."), frappe.PermissionError)
	return levels, settings


def footprints(levels, settings):
	"""({slot: square metres of floor it stands on}, {level: its slot}). A slot without a size counts as the bay size
	in the settings."""
	out, slot_of = {}, {}
	for r in frappe.db.sql(
		"""
		SELECT lv.name, lv.wt_area AS own, sl.name AS slot, sl.wt_length * sl.wt_breadth AS area
		FROM `tabWarehouse` lv JOIN `tabWarehouse` sl ON sl.name = lv.parent_warehouse
		WHERE lv.name IN %(levels)s
	""",
		{"levels": tuple(levels) or ("",)},
		as_dict=True,
	):
		slot_of[r.name] = r.slot
		out[r.slot] = max(out.get(r.slot, 0), flt(r.area) or flt(r.own))
	default = flt(settings.bay_area) or 1.5
	return {s: a or default for s, a in out.items()}, slot_of


def _stock_rows(shelves):
	"""Items in stock per level, totes included."""
	rows = frappe.db.sql(
		"""
		SELECT b.item_code, i.item_name, i.stock_uom AS uom, b.warehouse, b.actual_qty AS qty, b.stock_value AS value
		FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(whs)s AND b.actual_qty > 0
	""",
		{"whs": tuple(shelves.level_of) or ("",)},
		as_dict=True,
	)
	for r in rows:
		r.level = shelves.level_of[r.warehouse]
	return rows


# ── cost of space ──────────────────────────────────────────


def cost_of_space(filters):
	"""What each item's space costs a month, against what it earned. The rent of a slot is shared by its levels, and
	that of a level by the items on it, by how much of it they fill."""
	levels, settings = scope(filters, "enable_space_cost", money=True)
	rent, days = flt(settings.rent_per_area), cint(filters.get("days")) or 90
	if not rent:
		frappe.throw(_("Set the Rent per Square Metre in WMS Settings first."))
	area, slot_of = footprints(levels, settings)
	tiers = {}
	for slot in slot_of.values():
		tiers[slot] = tiers.get(slot, 0) + 1
	shelves, on = Shelves(levels), {}
	for r in _stock_rows(shelves):
		on.setdefault(r.level, []).append(r)
	rows = {}
	for lv, mine in on.items():
		space = area[slot_of[lv]] / tiers[slot_of[lv]]
		caps = shelves.caps.get(lv, {})
		part = [r.qty / caps[r.uom] if caps.get(r.uom) else None for r in mine]
		if None in part:  # no common measure: an equal share each
			part = [1.0] * len(mine)
		for r, p in zip(mine, part, strict=True):
			row = rows.setdefault(
				r.item_code,
				frappe._dict(item_code=r.item_code, item_name=r.item_name, qty=0, uom=r.uom, value=0, area=0),
			)
			row.qty += r.qty
			row.value += flt(r.value)
			row.area += space * p / sum(part)
	company = next(iter(levels.values())).company if levels else None
	earned = _earned(list(rows), company, days)
	for row in rows.values():
		row.cost = row.area * rent
		row.earned = earned.get(row.item_code, 0) / days * MONTH
		row.result = row.earned - row.cost
		row.currency = erpnext.get_company_currency(company)
	return sorted(rows.values(), key=lambda r: r.result)


def _earned(items, company, days):
	"""{item: what its deliveries brought above their cost} over the last `days`; returns count against it."""
	out = {}
	for parent, child, extra in (
		("Delivery Note", "Delivery Note Item", ""),
		("Sales Invoice", "Sales Invoice Item", "AND p.update_stock = 1"),
	):
		query = (
			"SELECT c.item_code, SUM(c.base_net_amount - c.incoming_rate * c.stock_qty) "
			"FROM `tab" + child + "` c JOIN `tab" + parent + "` p ON p.name = c.parent "
			"WHERE p.docstatus = 1 " + extra + " AND p.company = %(company)s AND p.posting_date >= %(since)s "
			"AND c.item_code IN %(items)s GROUP BY c.item_code"
		)
		for item, amount in frappe.db.sql(
			query,
			{"company": company, "since": add_days(nowdate(), -days), "items": tuple(items) or ("",)},
		):
			out[item] = out.get(item, 0) + flt(amount)
	return out


# ── space to rent ──────────────────────────────────────────


def space_to_rent(filters):
	"""Slots with nothing on them and nothing booked, added up per zone (or floor), with what they could bring."""
	levels, settings = scope(filters, "enable_space_rent")
	area, slot_of = footprints(levels, settings)
	shelves, taken = Shelves(levels), booked(levels)
	used = {slot_of[lv] for lv in levels if not shelves.empty(lv) or lv in taken}
	parents = {
		s.name: s.parent_warehouse
		for s in frappe.get_all(
			"Warehouse", {"name": ["in", list(area) or [""]]}, ["name", "parent_warehouse"]
		)
	}
	rows = {}
	for slot, size in area.items():
		row = rows.setdefault(
			parents[slot], frappe._dict(warehouse=parents[slot], slots=0, unused=0, area=0, total=0)
		)
		row.slots += 1
		row.total += size
		if slot not in used:
			row.unused += 1
			row.area += size
	company = next(iter(levels.values())).company if levels else None
	least = flt(settings.rent_smallest_area)
	out = [r for r in rows.values() if r.area and r.area >= least]
	for r in out:
		r.rent = r.area * (flt(settings.rent_out_per_area) or flt(settings.rent_per_area))
		r.currency = erpnext.get_company_currency(company)
	return sorted(out, key=lambda r: -r.area)


# ── when will we be full ───────────────────────────────────


def forecast(filters):
	"""Per floor and unit: how full the levels with a capacity are, how fast that grows, and when they are full."""
	levels, settings = scope(filters, "enable_forecast")
	days, warn = cint(settings.forecast_days) or 90, flt(settings.forecast_warn) or 85
	shelves, at = Shelves(levels), places(levels)
	measured = {(lv, uom): cap for lv, by_uom in shelves.caps.items() for uom, cap in by_uom.items() if cap}
	rows = {}
	for (lv, uom), cap in measured.items():
		row = rows.setdefault(
			(at[lv][0], uom), frappe._dict(warehouse=at[lv][0], uom=uom, capacity=0, qty=0, change=0)
		)
		row.capacity += cap
		row.qty += shelves.qty.get(lv, {}).get(uom, 0)
	for wh, uom, change in frappe.db.sql(
		"""
		SELECT s.warehouse, i.stock_uom, SUM(s.actual_qty) FROM `tabStock Ledger Entry` s
		JOIN `tabItem` i ON i.name = s.item_code
		WHERE s.warehouse IN %(whs)s AND s.posting_date > %(since)s AND s.is_cancelled = 0
		GROUP BY s.warehouse, i.stock_uom
	""",
		{"whs": tuple(shelves.level_of) or ("",), "since": add_days(nowdate(), -days)},
	):
		lv = shelves.level_of[wh]
		if (lv, uom) in measured:
			rows[at[lv][0], uom].change += flt(change)
	for r in rows.values():
		r.used = r.qty / r.capacity * 100
		r.per_week = r.change / days * 7
		left = r.capacity - r.qty
		r.days_left = 0 if left <= 0 else int(left / (r.change / days)) if r.change > 0 else None
		if r.days_left is not None and r.days_left > 3650:
			r.days_left = None  # ten years out is not a forecast
		r.full_on = add_days(nowdate(), r.days_left) if r.days_left is not None else None
		r.status = (
			_("Full")
			if left <= 0
			else _("Almost full")
			if r.used >= warn
			else _("Filling up")
			if r.days_left is not None
			else _("Not filling up")
		)
	return sorted(rows.values(), key=lambda r: (r.days_left is None, r.days_left or 0, -r.used))


# ── slotting ───────────────────────────────────────────────


def slotting(filters, most=50):
	"""Busy levels far from where the walk starts, each with a nearer level that is empty or holds slower stock."""
	levels, settings = scope(filters, "enable_slotting")
	start = settings.get("route_start")
	if not start:
		frappe.throw(_("Set Walk Starts At in WMS Settings first."))
	days, shelves, at = cint(settings.traffic_days) or 30, Shelves(levels), places([*levels, start])
	picks = {}
	for wh, item, n in frappe.db.sql(
		"""
		SELECT warehouse, item_code, COUNT(*) FROM `tabStock Ledger Entry`
		WHERE warehouse IN %(whs)s AND posting_date >= %(since)s AND is_cancelled = 0 AND actual_qty < 0
			AND voucher_type != 'Stock Reconciliation'
		GROUP BY warehouse, item_code
	""",
		{"whs": tuple(shelves.level_of) or ("",), "since": add_days(nowdate(), -days)},
	):
		lv = shelves.level_of[wh]
		picks[lv, item] = picks.get((lv, item), 0) + n
	on = {}
	for r in _stock_rows(shelves):
		on.setdefault(r.level, {}).setdefault(r.item_code, frappe._dict(r, qty=0)).qty += r.qty
	far = {lv: distance(at.get(start), at.get(lv)) for lv in levels}
	busy = {lv: sum(n for (l2, _i), n in picks.items() if l2 == lv) for lv in levels}
	near_first = sorted(levels, key=lambda lv: far[lv])
	taken, rows = set(booked(levels)) | shelves.rejected, []
	for (lv, item_code), n in sorted(picks.items(), key=lambda p: -p[1] * far[p[0][0]]):
		mine = on.get(lv, {}).get(item_code)
		if not mine or lv in taken or n < 2:
			continue
		item = _item(item_code)
		for other in near_first:
			if far[other] >= far[lv]:
				break
			if other in taken or busy[other] * 2 > n:  # it has to be clearly slower to be worth the work
				continue
			empty = shelves.empty(other)
			if empty and not shelves.fits(other, item, mine.qty):
				continue
			cap = shelves.caps.get(other, {}).get(item.stock_uom)
			if not empty and cap and mine.qty > cap:
				continue
			taken |= {lv, other}
			rows.append(
				frappe._dict(
					item_code=item_code,
					item_name=mine.item_name,
					picks=n,
					warehouse=lv,
					metres=far[lv],
					target=other,
					target_metres=far[other],
					saved=(far[lv] - far[other]) * 2 * n,
					how=_("Move it there, the level is empty")
					if empty
					else _("Swap with {0}").format(", ".join(sorted(on.get(other, {})))),
				)
			)
			break
		if len(rows) == most:
			break
	return rows


# ── supplier and transporter scorecard ─────────────────────


def scorecard(filters):
	"""Late, short, rejected and damaged deliveries per supplier, and damage per transporter."""
	settings = settings_for(filters.get("warehouse"))
	if not cint(settings.get("enable_scorecard")):
		frappe.throw(_("The scorecard is not enabled in WMS Settings."), frappe.PermissionError)
	frappe.has_permission("Purchase Receipt", "read", throw=True)
	late_after = cint(settings.scorecard_late_days)
	start = getdate(filters.get("from_date") or add_days(nowdate(), -90))
	end = getdate(filters.get("to_date") or nowdate())
	receipts = {
		r.name: r
		for r in frappe.get_list(
			"Purchase Receipt",
			filters={
				"docstatus": 1,
				"is_return": 0,
				"company": filters.get("company"),
				"posting_date": ["between", [start, end]],
			},
			fields=["name", "supplier", "posting_date"],
			limit_page_length=0,
		)
	}
	rows = {}

	def row(kind, party):
		return rows.setdefault(
			(kind, party),
			frappe._dict(party_type=kind, party=party, deliveries=0, late=0, short=0, rejected=0, damaged=0),
		)

	late, rejected = set(), set()
	for i in frappe.get_all(
		"Purchase Receipt Item",
		{"parent": ["in", list(receipts) or [""]]},
		["parent", "purchase_order_item", "schedule_date", "rejected_qty"],
	):
		r = receipts[i.parent]
		if i.schedule_date and date_diff(r.posting_date, i.schedule_date) > late_after:
			late.add(i.parent)
		if flt(i.rejected_qty):
			rejected.add(i.parent)
	for r in receipts.values():
		mine = row("Supplier", r.supplier)
		mine.deliveries += 1
		mine.late += r.name in late
		mine.rejected += r.name in rejected
	# short: an order line whose date has passed and that has not come in full
	for line in frappe.db.sql(
		"""
		SELECT p.supplier, COUNT(*) AS n FROM `tabPurchase Order Item` i JOIN `tabPurchase Order` p ON p.name = i.parent
		WHERE p.docstatus = 1 AND p.company = %(company)s AND i.schedule_date BETWEEN %(start)s AND %(end)s
			AND i.schedule_date < %(due)s AND i.received_qty < i.qty AND p.supplier IN %(suppliers)s
		GROUP BY p.supplier
	""",
		{
			"company": filters.get("company"),
			"start": start,
			"end": end,
			"due": add_days(nowdate(), -late_after),
			"suppliers": tuple(
				frappe.get_list("Supplier", pluck="name", limit_page_length=0)
				if frappe.has_permission("Supplier", "read")
				else []
			)
			or ("",),
		},
		as_dict=True,
	):
		row("Supplier", line.supplier).short += line.n
	for p in frappe.get_list(
		"Warehouse Problem",
		filters={
			"company": filters.get("company"),
			"reference_doctype": ["in", ["Purchase Receipt", "Gate Entry"]],
			"creation": ["between", [start, end]],
		},
		fields=["supplier", "transporter"],
		limit_page_length=0,
	):
		if p.supplier:
			row("Supplier", p.supplier).damaged += 1
		if p.transporter:
			row("Transporter", p.transporter).damaged += 1
	for party, n in frappe.db.sql(
		"""SELECT transporter, COUNT(*) FROM `tabGate Entry` WHERE docstatus = 1 AND entry_type = 'In'
		AND company = %(company)s AND posting_date BETWEEN %(start)s AND %(end)s AND IFNULL(transporter, '') != ''
		GROUP BY transporter""",
		{"company": filters.get("company"), "start": start, "end": end},
	):
		row("Transporter", party).deliveries += n
	for r in rows.values():
		bad = r.late + r.rejected + r.damaged
		r.score = max(0, round(100 - bad / r.deliveries * 100)) if r.deliveries else None
	return sorted(rows.values(), key=lambda r: (r.party_type, r.score is None, r.score or 0, r.party))


# ── bank and insurance report ──────────────────────────────


@frappe.whitelist()
def get_bank_report(warehouse: str):
	"""A dated PDF: what the system records as stock, by zone, with a floor map. Not a valuation certificate."""
	from frappe.utils.pdf import get_pdf

	html = frappe.render_template("warehouse_management/templates/bank_report.html", bank_report(warehouse))
	frappe.local.response.filename = f"stock-report-{nowdate()}.pdf"
	frappe.local.response.filecontent = get_pdf(html)
	frappe.local.response.type = "pdf"


def bank_report(warehouse):
	levels, settings = scope({"warehouse": warehouse}, "enable_bank_report", money=True)
	shelves, at = Shelves(levels), places(levels)
	value = {}
	for r in _stock_rows(shelves):
		v = value.setdefault(r.level, [0, set()])
		v[0] += flt(r.value)
		v[1].add(r.item_code)
	b = _floor_bounds(warehouse)
	zones = frappe.db.sql(
		"""SELECT name, warehouse_name AS label, lft, rgt FROM `tabWarehouse`
		WHERE lft >= %(lft)s AND rgt <= %(rgt)s AND wt_warehouse_type IN ('Floor', 'Zone') ORDER BY lft DESC""",
		b,
		as_dict=True,
	)
	bounds = {
		w.name: w
		for w in frappe.get_all(
			"Warehouse", {"name": ["in", list(levels) or [""]]}, ["name", "lft", "rgt", "parent_warehouse"]
		)
	}
	rows, slots = {}, {}
	for lv in levels:
		w = bounds[lv]
		zone = next((z for z in zones if z.lft <= w.lft and z.rgt >= w.rgt), None)  # the innermost one
		row = rows.setdefault(
			zone.name if zone else "",
			frappe._dict(
				label=zone.label if zone else _("Other"),
				lft=zone.lft if zone else 0,
				levels=0,
				used=0,
				value=0,
				items=set(),
			),
		)
		row.levels += 1
		amount, items = value.get(lv, (0, set()))
		row.used += bool(items)
		row.value += amount
		row["items"] |= items
		floor, x, y = at[lv]
		slots.setdefault(floor, {})[w.parent_warehouse] = [
			x,
			y,
			(slots.get(floor, {}).get(w.parent_warehouse) or [0, 0, 0])[2] + amount,
		]
	top = max((s[2] for f in slots.values() for s in f.values()), default=0) or 1
	company = frappe.db.get_value("Warehouse", warehouse, "company")
	labels = dict(
		frappe.get_all(
			"Warehouse", {"name": ["in", list(slots) or [""]]}, ["name", "warehouse_name"], as_list=1
		)
	)
	maps = []
	for floor, places_ in slots.items():
		left, up = min(s[0] for s in places_.values()), min(s[1] for s in places_.values())
		wide = max(s[0] for s in places_.values()) - left + 1.5
		deep = max(s[1] for s in places_.values()) - up + 1.5
		scale = min(660 / wide, 380 / deep, 40)
		maps.append(
			{
				"label": labels.get(floor) or _("Levels outside a floor"),
				"width": round(wide * scale),
				"height": round(deep * scale),
				"slots": [
					{
						"x": round((s[0] - left) * scale, 1),
						"y": round((s[1] - up) * scale, 1),
						"size": round(1.2 * scale, 1),
						"color": ("#e5e7eb", "#bfdbfe", "#60a5fa", "#2563eb", "#1e3a8a")[
							min(1 + int(s[2] / top * 4), 4) if s[2] else 0
						],
					}
					for s in places_.values()
				],
			}
		)
	return {
		"company": company,
		"warehouse": warehouse,
		"at": now_datetime(),
		"by": frappe.utils.get_fullname(),
		"currency": erpnext.get_company_currency(company),
		"rows": sorted(rows.values(), key=lambda r: r.lft),
		"total": sum(r.value for r in rows.values()),
		"maps": maps,
		"disclaimer": settings.bank_disclaimer
		or _(
			"This report shows what the stock system recorded at the time above. It is not a certified valuation."
		),
	}
