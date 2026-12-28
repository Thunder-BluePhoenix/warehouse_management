"""What needs attention: the map's Colour By views and the Warehouse Health Check.

Read-only. Each part has its own checkbox in WMS Settings (off by default), checked here as well as in the screens,
and each warehouse follows its own WMS Settings: one that has a feature off is left out of the answer."""

import erpnext
import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, fmt_money, getdate, now_datetime, nowdate

from warehouse_management.api.losses import losses_view
from warehouse_management.api.shop import gaps_view, sales_view
from warehouse_management.api.warehouse_3d import (
	_capacities,
	_floor_bounds,
	_locate,
	_permitted_warehouses,
	_require_view_permission,
	settings_for_name,
	stock_by_uom,
	totes_at,
	weights,
)
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	settings_for,
	settings_names,
)

HEAT = ("#38bdf8", "#4ade80", "#facc15", "#fb923c", "#ef4444")  # low to high
GREEN, GREY, AMBER, RED = "#4ade80", "#94a3b8", "#fb923c", "#ef4444"
VALUE_ROLES = {"Stock Manager", "System Manager"}  # when WMS Settings names none
VIEW_FLAGS = {
	"Stock Value": "enable_money_view",
	"Safety": "enable_safety_view",
	"Traffic": "enable_traffic_view",
	"Idle Stock": "enable_idle_view",
	"Expiry": "enable_expiry_view",
	"Count Progress": "enable_count_view",
	"Free to Sell": "enable_sellable_view",
	"Vehicle Status": "enable_vehicle_yard",
	"Sales": "enable_sales_view",
	"Missing from Shelves": "enable_shelf_gaps",
	"Losses": "enable_loss_watch",
}
SHELF_VIEWS = {
	"Sales",
	"Missing from Shelves",
	"Losses",
}  # these need Stock per Shelf from Till Sales as well
ROWS = 50  # worst cases listed per Health Check section; the count covers all of them


def can_see_value(settings):
	roles = {r.role for r in settings.get("value_roles") or []} or VALUE_ROLES
	return bool(roles & set(frappe.get_roles()))


def views_for(settings):
	"""The Colour By views these WMS Settings offer the current user."""
	if not cint(settings.get("enable_color_by")):
		return []
	return [
		view
		for view, flag in VIEW_FLAGS.items()
		if cint(settings.get(flag))
		and (view != "Stock Value" or can_see_value(settings))
		and (view not in SHELF_VIEWS or cint(settings.get("enable_shelf_stock")))
	]


def _where_enabled(warehouses, enabled):
	"""The warehouses whose own WMS Settings pass `enabled`."""
	ws = settings_names(warehouses)
	verdict = {name: enabled(settings_for_name(name)) for name in set(ws.values())}
	return [w for w in warehouses if verdict.get(ws.get(w))]


# ── stock facts shared by the map and the Health Check ──


def idle_stock(warehouses):
	"""Each item in stock per warehouse with the days since it last moved there. A Stock Reconciliation (a count) is
	not a movement, except as the first entry (opening stock)."""
	# ponytail: moving stock to another location restarts its clock, and the item's whole ledger in the warehouse is
	# read; keep a last-moved date per Bin if either starts to matter
	rows = frappe.db.sql(
		"""
		SELECT b.item_code, i.item_name, i.stock_uom AS uom, b.warehouse, b.actual_qty AS qty, b.stock_value AS value,
			COALESCE(
				MAX(IF(s.voucher_type != 'Stock Reconciliation', s.posting_date, NULL)), MIN(s.posting_date)
			) AS moved
		FROM `tabBin` b
		JOIN `tabItem` i ON i.name = b.item_code
		JOIN `tabStock Ledger Entry` s
			ON s.item_code = b.item_code AND s.warehouse = b.warehouse AND s.is_cancelled = 0
		WHERE b.warehouse IN %(whs)s AND b.actual_qty > 0
		GROUP BY b.name
	""",
		{"whs": tuple(warehouses) or ("",)},
		as_dict=True,
	)
	for r in rows:
		r.days = max(date_diff(nowdate(), r.moved), 0)
	return rows


def expiring_batches(warehouses, until=None):
	"""Batches in stock that have an expiry date (up to `until`), per warehouse, expired ones included."""
	if not warehouses:
		return []
	from erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle import get_auto_batch_nos

	stock = get_auto_batch_nos(
		frappe._dict(warehouse=list(warehouses), for_stock_levels=True, ignore_reserved_stock=True)
	)
	filters = {"name": ["in", list({b.batch_no for b in stock}) or [""]], "expiry_date": ["is", "set"]}
	batches = {
		b.name: b
		for b in frappe.get_all("Batch", filters=filters, fields=["name", "item", "item_name", "expiry_date"])
	}
	rate = {
		(b.item_code, b.warehouse): flt(b.valuation_rate)
		for b in frappe.get_all(
			"Bin", {"warehouse": ["in", list(warehouses)]}, ["item_code", "warehouse", "valuation_rate"]
		)
	}
	out = []
	for b in stock:
		batch = batches.get(b.batch_no)
		if not batch or (until and getdate(batch.expiry_date) > getdate(until)):
			continue
		out.append(
			frappe._dict(
				batch=batch.name,
				item_code=batch.item,
				item_name=batch.item_name,
				warehouse=b.warehouse,
				qty=flt(b.qty),
				value=flt(b.qty) * rate.get((batch.item, b.warehouse), 0),
				days=date_diff(batch.expiry_date, nowdate()),
			)
		)
	return out


def movements(level_of, days):
	"""{level: stock movements in the last `days`}, those of the totes on it included; counts are not movements."""
	out = {}
	for wh, n in frappe.db.sql(
		"""
		SELECT warehouse, COUNT(*) FROM `tabStock Ledger Entry`
		WHERE warehouse IN %(whs)s AND posting_date >= %(since)s AND is_cancelled = 0
			AND voucher_type != 'Stock Reconciliation'
		GROUP BY warehouse
	""",
		{"whs": tuple(level_of) or ("",), "since": add_days(nowdate(), -days)},
	):
		out[level_of[wh]] = out.get(level_of[wh], 0) + n
	return out


def last_counted(levels):
	"""{level: when its last approved count was, or None}. A count of a floor, zone or slot covers every level in it."""
	return dict(
		frappe.db.sql(
			"""
		SELECT w.name, MAX(cc.counted_at)
		FROM `tabWarehouse` w
		LEFT JOIN (
			SELECT loc.lft, loc.rgt, c.counted_at FROM `tabCycle Count` c
			JOIN `tabWarehouse` loc ON loc.name = c.location WHERE c.docstatus = 1
		) cc ON cc.lft <= w.lft AND cc.rgt >= w.rgt
		WHERE w.name IN %(levels)s GROUP BY w.name
	""",
			{"levels": tuple(levels) or ("",)},
		)
	)


def latest_counts(levels, since):
	"""{level: the newest Cycle Count that covers it}: an open one, or one approved and counted since `since`."""
	rows = frappe.db.sql(
		"""
		SELECT w.name AS level, c.name, c.status, c.docstatus, c.counted_at
		FROM `tabCycle Count` c
		JOIN `tabWarehouse` loc ON loc.name = c.location
		JOIN `tabWarehouse` w ON w.lft >= loc.lft AND w.rgt <= loc.rgt
		WHERE w.name IN %(levels)s AND (c.docstatus = 0 OR (c.docstatus = 1 AND c.counted_at >= %(since)s))
		ORDER BY c.creation
	""",
		{"levels": tuple(levels) or ("",), "since": since},
		as_dict=True,
	)
	return {r.level: r for r in rows}  # the last one stays


def count_rows(counts, level_of):
	"""{level: its rows} in the count that covers it; what was found in a tote counts where the tote stands."""
	out = {}
	for r in frappe.get_all(
		"Cycle Count Item",
		{"parent": ["in", list({c.name for c in counts.values()}) or [""]]},
		["parent", "warehouse", "counted", "variance", "counted_serials", "expected_serials"],
	):
		lv = level_of.get(r.warehouse)
		if lv in counts and counts[lv].name == r.parent:
			out.setdefault(lv, []).append(r)
	return out


# ── Colour By ──


@frappe.whitelist()
def get_level_colors(warehouse: str, view: str):
	"""How to colour every level under `warehouse` in one view:
	{legend: [{color, label}], levels: {level: [index in legend, text]}}. A higher index needs more attention."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	settings = settings_for(warehouse)
	if view not in views_for(settings):
		frappe.throw(_("{0} is not enabled for you in WMS Settings.").format(_(view)), frappe.PermissionError)
	allowed = _permitted_warehouses()
	b = _floor_bounds(warehouse)
	levels = [
		lv
		for lv in frappe.db.sql(
			"""
			SELECT name, warehouse_name AS label, parent_warehouse AS slot, wt_max_weight_kg AS max_kg, company
			FROM `tabWarehouse`
			WHERE lft >= %(lft)s AND rgt <= %(rgt)s AND wt_warehouse_type = 'Level' AND disabled = 0
			ORDER BY warehouse_name
		""",
			b,
			as_dict=True,
		)
		if lv.name in allowed
	]
	on = set(_where_enabled([lv.name for lv in levels], lambda s: view in views_for(s)))
	levels = [lv for lv in levels if lv.name in on]
	level_of = _level_of([lv.name for lv in levels])
	legend, colors = _VIEWS[view](levels, level_of, settings)
	return {"legend": [{"color": c, "label": t} for c, t in legend], "levels": colors}


def _level_of(levels):
	"""{warehouse holding stock: the level it counts at}: the levels themselves and the totes on them."""
	return {lv: lv for lv in levels} | {t: loc for t, (loc, _id) in totes_at(levels).items()}


def _stocked(warehouses):
	return frappe.get_all(
		"Bin", {"warehouse": ["in", list(warehouses) or [""]], "actual_qty": ["!=", 0]}, pluck="warehouse"
	)


def _money(levels, level_of, settings):
	value = {}
	for r in frappe.get_all(
		"Bin",
		{"warehouse": ["in", list(level_of) or [""]], "actual_qty": ["!=", 0]},
		["warehouse", "stock_value"],
	):
		lv = level_of[r.warehouse]
		value[lv] = value.get(lv, 0) + flt(r.stock_value)
	currency = erpnext.get_company_currency(levels[0].company) if levels else None
	high = flt(settings.value_high) or max(value.values(), default=0) or 1
	money = lambda v: fmt_money(v, 0, currency)  # noqa: E731
	step = len(HEAT)
	legend = [(HEAT[i], _("up to {0}").format(money(high * (i + 1) / step))) for i in range(step - 1)]
	legend.append((HEAT[-1], _("over {0}").format(money(high * (step - 1) / step))))
	return legend, {
		lv: [max(min(int(v / high * step), step - 1), 0), money(v)] for lv, v in value.items() if v
	}


def _safety(levels, level_of, settings):
	kg = weights(level_of)
	heavy, high = flt(settings.safety_heavy_kg) or 200, cint(settings.safety_high_level) or 3
	parking = set()
	where = _locate([lv.name for lv in levels])
	floors = {w["floor"] for w in where.values() if w["floor"]}
	if floors:
		parking = set(
			frappe.get_all(
				"Warehouse", {"name": ["in", list(floors)], "wt_render_mode": "Parking"}, pluck="name"
			)
		)
	legend = [
		(GREEN, _("OK")),
		(GREY, _("Weight not known")),
		(AMBER, _("Heavy and high (from {0} kg, level {1})").format(f"{heavy:g}", high)),
		(RED, _("Overloaded")),
	]
	out, height = {}, {}
	for lv in levels:  # by name, as the rack is drawn: the first is the ground level
		height[lv.slot] = height.get(lv.slot, 0) + 1
		w = kg.get(lv.name)
		if not w:
			continue
		text = f"{w['kg']:,.0f}{'+' if w['partial'] else ''} kg"
		if flt(lv.max_kg) and w["kg"] > flt(lv.max_kg):
			out[lv.name] = [3, f"{text} / {flt(lv.max_kg):,.0f} kg"]
		elif w["kg"] >= heavy and height[lv.slot] >= high and where[lv.name]["floor"] not in parking:
			out[lv.name] = [2, text]
		else:
			out[lv.name] = [1 if w["partial"] else 0, text]
	return legend, out


def _traffic(levels, level_of, settings):
	days = cint(settings.traffic_days) or 30
	# stock that nobody touches is part of the picture; an empty, unused level is not
	moves = {level_of[w]: 0 for w in _stocked(level_of)} | movements(level_of, days)
	top = max(moves.values(), default=0) or 1
	names = (_("No movement in {0} days").format(days), _("Quiet"), _("Some"), _("Busy"), _("Busiest"))
	legend = list(zip(HEAT, names, strict=True))
	return legend, {
		lv: [min(1 + int(n / top * 4), 4) if n else 0, _("Movements: {0}").format(n)]
		for lv, n in moves.items()
	}


def _idle(levels, level_of, settings):
	limit = cint(settings.idle_days) or 90
	oldest = {}
	for r in idle_stock(level_of):
		lv = level_of[r.warehouse]
		oldest[lv] = max(oldest.get(lv, 0), r.days)
	legend = [
		(GREEN, _("Moved in the last {0} days").format(limit // 2)),
		(AMBER, _("Up to {0} days").format(limit)),
		(RED, _("Idle for {0} days or more").format(limit)),
	]
	return legend, {
		lv: [2 if d >= limit else 1 if d > limit // 2 else 0, _("Days idle: {0}").format(d)]
		for lv, d in oldest.items()
	}


def _expiry(levels, level_of, settings):
	limit = cint(settings.expiry_days) or 30
	first = {}
	for r in expiring_batches(level_of):
		lv = level_of[r.warehouse]
		first[lv] = min(first.get(lv, r.days), r.days)
	legend = [
		(GREEN, _("Later than {0} days").format(limit)),
		(AMBER, _("Within {0} days").format(limit)),
		(RED, _("Expired")),
	]
	return legend, {lv: [2 if d < 0 else 1 if d <= limit else 0, _expiry_text(d)] for lv, d in first.items()}


def _count_progress(levels, level_of, settings):
	"""How far the counting is. A difference shows only to those who may approve: a counter must not learn it."""
	from warehouse_management.warehouse_management_system.doctype.cycle_count.cycle_count import differs

	days = cint(settings.count_progress_days) or 7
	approver = frappe.has_permission("Cycle Count", "submit")
	counts = latest_counts([lv.name for lv in levels], add_days(now_datetime(), -days))
	rows = count_rows(counts, level_of)
	legend = [
		(GREEN, _("Counted")),
		(GREY, _("Not counted in the last {0} days").format(days)),
		(AMBER, _("On a count, not finished")),
	]
	if approver:
		legend.append((RED, _("Counted, with a difference")))
	out = {}
	for lv in {level_of[w] for w in _stocked(level_of)} | set(rows):
		count, mine = counts.get(lv), rows.get(lv, [])
		if not count:
			out[lv] = [1, _("Not counted")]
			continue
		done = sum(cint(r.counted) for r in mine)
		if count.status == "Counting" and (done < len(mine) or not mine):
			out[lv] = [2, _("{0} of {1} counted").format(done, len(mine))]
		elif approver and count.status != "Counting" and any(differs(r) for r in mine):
			out[lv] = [
				3,
				_("Difference, corrected") if count.docstatus else _("Difference, waits for approval"),
			]
		else:
			out[lv] = [0, _("Counted, approved") if count.docstatus else _("Counted")]
	return legend, out


def _sellable(levels, level_of, settings):
	"""How much of the stock is still free, item by item: units of different items are never added together."""
	from warehouse_management.api.refill import _stock

	items = frappe.get_all(
		"Bin", {"warehouse": ["in", list(level_of) or [""]], "actual_qty": [">", 0]}, pluck="item_code"
	)
	legend = [
		(GREEN, _("Free to sell")),
		(AMBER, _("Partly promised")),
		(RED, _("All promised")),
	]
	rows = {}
	for b in _stock(set(items)):
		if level_of.get(b.warehouse) == b.level:
			free = flt(b.free) + (0 if cint(settings.sellable_counts_holds) else b.held)
			rows.setdefault(b.level, []).append((max(min(free, b.actual_qty), 0), flt(b.actual_qty)))
	out = {}
	for lv, mine in rows.items():
		some, whole = any(f for f, _q in mine), all(f >= q for f, q in mine)
		if len(mine) == 1:
			text = _("{0} of {1} free").format(f"{mine[0][0]:g}", f"{mine[0][1]:g}")
		else:
			text = _("{0} of {1} items have free stock").format(sum(1 for f, _q in mine if f), len(mine))
		out[lv] = [0 if whole else 1 if some else 2, text]
	return legend, out


def _expiry_text(days):
	if days < 0:
		return _("Expired {0} days ago").format(-days)
	return _("Expires today") if not days else _("Expires in {0} days").format(days)


def _vehicles(levels, level_of, settings):
	from warehouse_management.api.yard import status_colors

	return status_colors(levels, level_of, settings)


_VIEWS = {
	"Stock Value": _money,
	"Safety": _safety,
	"Traffic": _traffic,
	"Idle Stock": _idle,
	"Expiry": _expiry,
	"Count Progress": _count_progress,
	"Free to Sell": _sellable,
	"Vehicle Status": _vehicles,
	"Sales": sales_view,
	"Missing from Shelves": gaps_view,
	"Losses": losses_view,
}


# ── Warehouse Health Check ──


@frappe.whitelist()
def get_health(company: str, warehouse: str | None = None):
	"""What is wrong in the warehouse today, the worst first. Idle stock and expiry work on any ERPNext warehouse;
	overfull and uncounted locations need the Level role."""
	_require_view_permission()
	settings = settings_for(warehouse)
	if warehouse:
		frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	filters = {"company": company, "is_group": 0, "disabled": 0}
	if warehouse:
		b = _floor_bounds(warehouse)
		filters.update(lft=[">=", b.lft], rgt=["<=", b.rgt])
	found = {
		w.name: w
		for w in frappe.get_list(
			"Warehouse",
			filters=filters,
			fields=["name", "wt_warehouse_type", "wt_max_weight_kg"],
			limit_page_length=0,
		)
	}
	# a tote counts where it stands, so it is taken from its level and not on its own
	levels = [w for w in found if found[w].wt_warehouse_type == "Level"]
	level_of = {w: w for w in found if found[w].wt_warehouse_type != "Tote"} | _level_of(levels)
	on = set(_where_enabled(list(set(level_of.values())), lambda s: cint(s.get("enable_health_check"))))
	if not on:
		frappe.throw(
			_("The Health Check is not enabled in WMS Settings for these warehouses."), frappe.PermissionError
		)
	level_of = {w: lv for w, lv in level_of.items() if lv in on}
	levels = [lv for lv in levels if lv in on]
	if not warehouse and len(set(settings_names(list(on)).values())) == 1:
		settings = settings_for(
			next(iter(on))
		)  # the whole company follows one WMS Settings: its limits apply

	return _health(company, settings, level_of, levels, found, set(_where_enabled(list(on), can_see_value)))


def _health(company, settings, level_of, levels, found, valued):
	checks = [
		_check_idle(level_of, cint(settings.idle_days) or 90),
		_check_expiry(level_of, cint(settings.expiry_days) or 30),
		_check_overfull(levels, level_of, found),
		_check_counts(levels, level_of, cint(settings.count_overdue_days) or 90),
	]
	if cint(settings.health_more_checks):
		checks += [
			_check_nearly_empty(levels, flt(settings.nearly_empty_percent) or 10),
			_check_differences(levels, level_of),
		]
		if settings.route_start:
			checks.append(_check_far(levels, level_of, settings))
	for c in checks:
		for r in c["rows"]:
			if r["warehouse"] not in valued:
				r.pop("value", None)
		c["count"] = len(c["rows"])
		c["value"] = sum(flt(r.get("value")) for r in c["rows"]) if c.pop("has_value", 0) and valued else None
		c["rows"] = c["rows"][:ROWS]
	where = _locate(list({r["warehouse"] for c in checks for r in c["rows"]}))
	for c in checks:
		for r in c["rows"]:
			loc = where[r["warehouse"]]
			r["floor"], r["slot"] = loc["floor"], loc["slot"]  # both set: the map can open it
	return {
		"checks": checks,
		"currency": erpnext.get_company_currency(company),
		"show_value": bool(valued),
		"has_levels": bool(levels),
	}


def _check_idle(level_of, limit):
	rows = [r for r in idle_stock(level_of) if r.days >= limit]
	rows.sort(key=lambda r: (-flt(r.value), -r.days))
	return {
		"key": "idle",
		"title": _("Stock with no movement for {0} days").format(limit),
		"hint": _("Money and space tied up. Sell it, return it or move it out of the way."),
		"has_value": 1,
		"rows": [
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"warehouse": level_of[r.warehouse],
				"detail": _("{0} days, {1} {2}").format(r.days, f"{flt(r.qty):g}", r.uom),
				"value": flt(r.value),
			}
			for r in rows
		],
	}


def _check_expiry(level_of, limit):
	rows = sorted(expiring_batches(level_of, add_days(nowdate(), limit)), key=lambda r: (r.days, -r.value))
	return {
		"key": "expiry",
		"title": _("Batches expired or expiring within {0} days").format(limit),
		"hint": _("Use or sell the ones still in date first. Take expired batches out of the picking area."),
		"has_value": 1,
		"rows": [
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"warehouse": level_of[r.warehouse],
				"detail": _("Batch {0}: {1}").format(r.batch, _expiry_text(r.days)),
				"value": r.value,
				"bad": r.days < 0,
			}
			for r in rows
		],
	}


def _check_overfull(levels, level_of, found):
	known = set(levels)
	level_of = {w: lv for w, lv in level_of.items() if lv in known}
	stock, kg, caps = stock_by_uom(level_of), weights(level_of), _capacities(levels or [""])
	rows = []
	for lv in levels:
		over = [
			(s["qty"] / cap, f"{s['qty']:g} / {cap:g} {uom}")
			for uom, s in stock.get(lv, {}).items()
			if (cap := caps.get(lv, {}).get(uom)) and s["qty"] > cap
		]
		limit, load = flt(found[lv].wt_max_weight_kg), kg.get(lv, {}).get("kg", 0)
		if limit and load > limit:
			over.append((load / limit, f"{load:,.0f} / {limit:,.0f} kg"))
		if over:
			over.sort(reverse=True)
			rows.append(
				{"warehouse": lv, "detail": ", ".join(t for _r, t in over), "ratio": over[0][0], "bad": 1}
			)
	rows.sort(key=lambda r: -r["ratio"])
	return {
		"key": "overfull",
		"title": _("Locations over their limit"),
		"hint": _("A safety and damage risk. Move some of this stock, or correct the limit."),
		"needs_levels": 1,
		"rows": rows,
	}


def _check_counts(levels, level_of, limit):
	stocked = {level_of[w] for w in _stocked(level_of)} & set(levels)
	rows = []
	for wh, counted in last_counted(stocked).items():
		days = date_diff(nowdate(), counted) if counted else None
		if days is None or days > limit:
			rows.append(
				{
					"warehouse": wh,
					"detail": _("Counted {0} days ago").format(days) if counted else _("Never counted"),
					"days": days,
				}
			)
	rows.sort(key=lambda r: (r["days"] is not None, -(r["days"] or 0), r["warehouse"]))
	return {
		"key": "counts",
		"title": _("Locations not counted for {0} days").format(limit),
		"hint": _("Stock figures here may be wrong. Start a Cycle Count."),
		"needs_levels": 1,
		"rows": rows,
	}


def _check_nearly_empty(levels, limit):
	from warehouse_management.api.space import Shelves

	rules = {r.name: r for r in frappe.get_all("Warehouse", {"name": ["in", levels or [""]]}, ["name"])}
	shelves = Shelves(rules)
	fill = {lv: shelves.fill(lv) for lv in levels}
	rows = [
		{"warehouse": lv, "detail": _("{0}% full").format(f"{f * 100:.0f}"), "ratio": f}
		for lv, f in fill.items()
		if f and f * 100 <= limit
	]
	rows.sort(key=lambda r: (r["ratio"], r["warehouse"]))
	return {
		"key": "nearly_empty",
		"title": _("Levels at most {0}% full").format(f"{limit:g}"),
		"hint": _("Space that can be freed. The Tidy-up Plan on the map suggests where the stock fits."),
		"needs_levels": 1,
		"rows": rows,
	}


def _check_differences(levels, level_of, days=180):
	"""Levels where more than one approved count in half a year found a difference."""
	from warehouse_management.warehouse_management_system.doctype.cycle_count.cycle_count import differs

	known, off = set(levels), {}
	for r in frappe.db.sql(
		"""
		SELECT i.parent, i.warehouse, i.variance, i.counted_serials, i.expected_serials
		FROM `tabCycle Count Item` i JOIN `tabCycle Count` c ON c.name = i.parent
		WHERE c.docstatus = 1 AND c.counted_at >= %(since)s AND i.warehouse IN %(whs)s
	""",
		{"since": add_days(now_datetime(), -days), "whs": tuple(level_of) or ("",)},
		as_dict=True,
	):
		if level_of[r.warehouse] in known and differs(r):
			off.setdefault(level_of[r.warehouse], set()).add(r.parent)
	rows = [
		{"warehouse": lv, "detail": _("{0} counts with a difference").format(len(c)), "n": len(c), "bad": 1}
		for lv, c in off.items()
		if len(c) > 1
	]
	rows.sort(key=lambda r: (-r["n"], r["warehouse"]))
	return {
		"key": "differences",
		"title": _("Repeated count differences"),
		"hint": _("Theft, mis-picks or poor scanning. Find out what happens at these levels."),
		"needs_levels": 1,
		"rows": rows,
	}


def _check_far(levels, level_of, settings):
	from warehouse_management.api.route import distance, places

	days = cint(settings.traffic_days) or 30
	moves = movements({w: lv for w, lv in level_of.items() if lv in set(levels)}, days)
	at = places([*levels, settings.route_start])
	far = {lv: distance(at.get(settings.route_start), at.get(lv)) for lv in levels}
	middle = sorted(far.values())[len(far) // 2] if far else 0
	busy = sorted(moves, key=lambda lv: -moves[lv])[: max(len(moves) // 4, 1)]  # the busiest quarter
	rows = [
		{
			"warehouse": lv,
			"detail": _("{0} movements in {1} days, {2} m away").format(moves[lv], days, f"{far[lv]:.0f}"),
			"walk": moves[lv] * far[lv],
		}
		for lv in busy
		if moves[lv] > 1 and far[lv] > middle
	]
	rows.sort(key=lambda r: -r["walk"])
	return {
		"key": "far",
		"title": _("Busy levels far from the start of the walk"),
		"hint": _("Extra walking on every order. The Slotting Suggestions report names a nearer level."),
		"needs_levels": 1,
		"rows": rows,
	}


# ── the monthly summary email ──


def email_health():
	"""Scheduler (monthly): the Health Check in short, for each WMS Settings that names recipients. Stock value is left
	out: an email goes further than the roles that may see it."""
	for name in frappe.get_all("WMS Settings", {"enable_health_check": 1}, pluck="name"):
		settings = settings_for_name(name)
		to = [a.strip() for a in (settings.health_recipients or "").splitlines() if a.strip()]
		if not to:
			continue
		for company in frappe.get_all("Company", pluck="name"):
			found = {
				w.name: w
				for w in frappe.get_all(
					"Warehouse",
					{"company": company, "is_group": 0, "disabled": 0},
					["name", "wt_warehouse_type", "wt_max_weight_kg"],
				)
			}
			ws = settings_names(list(found))
			levels = [w for w in found if found[w].wt_warehouse_type == "Level"]
			level_of = {w: w for w in found if found[w].wt_warehouse_type != "Tote"} | _level_of(levels)
			level_of = {w: lv for w, lv in level_of.items() if ws.get(lv) == name}
			if not level_of:
				continue
			checks = _health(
				company, settings, level_of, [lv for lv in levels if ws.get(lv) == name], found, set()
			)
			rows = "".join(
				f"<tr><td>{c['title']}</td><td align='right'><b>{c['count']}</b></td></tr>"
				for c in checks["checks"]
			)
			link = frappe.utils.get_url("/app/wms-health")
			frappe.sendmail(
				recipients=to,
				subject=_("Warehouse Health Check: {0}").format(company),
				message=f"<table cellpadding='6'>{rows}</table><p><a href='{link}'>{_('Open the Health Check')}</a></p>",
			)
