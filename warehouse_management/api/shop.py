"""Shops: what each shelf has left, what sells and what is missing, from the sales of the tills.

ERPNext's till sells from one warehouse (Till Sells From, on a building, floor or zone), not from a shelf. So the total of
a shop floor is always ERPNext's own, and a shelf's share of it is an estimate: what was on it at its last check or
refill, less what was sold since. Refill Rules say which items belong on a shelf. Nothing here runs while a till
sells: everything is worked out when it is looked at. Off until Enable Stock per Shelf from Till Sales is ticked.
Which shelf a piece came from, and what went missing, is in api/losses.py."""

import json

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	cint,
	flt,
	fmt_money,
	get_datetime,
	getdate,
	now_datetime,
	nowdate,
	pretty_date,
)

from warehouse_management.api import losses
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	settings_for,
	settings_names,
)

# a rise in stock through one of these is not a delivery to the shop floor: goods came back, or a count corrected it
NOT_INBOUND = ("Sales Invoice", "POS Invoice", "Delivery Note", "Stock Reconciliation")
CHECKS = 12  # shelves suggested for a check
GREEN, AMBER, RED, GREY = "#4ade80", "#facc15", "#ef4444", "#94a3b8"


def _settings_of(levels):
	names = settings_names(levels)
	docs = {n: frappe.get_cached_doc("WMS Settings", n) for n in set(names.values()) if n}
	return {lv: docs[n] for lv, n in names.items() if n}


def till_places(levels, flag=None):
	"""{shelf: the warehouse its till sells from}, for the levels whose WMS Settings have shelf stock on (and `flag`)."""
	if not levels or not frappe.db.exists("WMS Settings", {"enable_shelf_stock": 1}):
		return {}
	on = [
		lv
		for lv, s in _settings_of(levels).items()
		if cint(s.enable_shelf_stock) and (not flag or cint(s.get(flag)))
	]
	return dict(
		frappe.db.sql(
			"""
			SELECT h.name, a.wt_sells_from FROM `tabWarehouse` h
			JOIN `tabWarehouse` a ON a.lft <= h.lft AND a.rgt >= h.rgt AND IFNULL(a.wt_sells_from, '') != ''
			WHERE h.name IN %(levels)s ORDER BY a.lft
		""",  # the nearest one around the shelf comes last and stays
			{"levels": tuple(on) or ("",)},
		)
	)


RULE_FIELDS = ("name", "item_code", "item_name", "stock_uom", "warehouse", "min_qty", "max_qty", "sell_order")
RULE_FIELDS += ("shelf_qty", "floor_qty", "checked_at", "settled_at", "tag", "seen_qty", "taken_qty")


def _rules(items=None, levels=None, lock=False):
	filters = {"disabled": 0}
	if items is not None:
		filters["item_code"] = ["in", list(items) or [""]]
	if levels is not None:
		filters["warehouse"] = ["in", list(levels) or [""]]
	# a locked read sees what another check or refill of the item has just stored; a plain one might not
	rules = frappe.db.get_values("Refill Rule", filters, RULE_FIELDS, as_dict=True, for_update=lock)
	return sorted(rules, key=lambda r: (cint(r.sell_order), r.warehouse, r.name))


def _on_floor(items, places):
	"""{(item, till warehouse): qty}: ERPNext's stock, less what tills sold but have not booked yet."""
	if not items or not places:
		return {}
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import get_pos_reserved_qty_map

	stock = {
		(b.item_code, b.warehouse): flt(b.actual_qty)
		for b in frappe.get_all(
			"Bin",
			{"item_code": ["in", list(items)], "warehouse": ["in", list(places)]},
			["item_code", "warehouse", "actual_qty"],
		)
	}
	for key, qty in get_pos_reserved_qty_map(set(items), set(places)).items():
		stock[key] = stock.get(key, 0) - flt(qty)
	return stock


def _arrived(groups):
	"""{(item, till warehouse): what was brought to the shop floor since the group's shelves were last worked out}."""
	since = {k: get_datetime(t) for k, t in groups.items() if t}
	if not since:
		return {}
	out = {}
	for r in frappe.get_all(
		"Stock Ledger Entry",
		{
			"item_code": ["in", list({i for i, _w in since})],
			"warehouse": ["in", list({w for _i, w in since})],
			"creation": [">", min(since.values())],
			"actual_qty": [">", 0],
			"is_cancelled": 0,
			"voucher_type": ["not in", NOT_INBOUND],
		},
		["item_code", "warehouse", "actual_qty", "creation"],
	):
		key = (r.item_code, r.warehouse)
		if key in since and get_datetime(r.creation) > since[key]:
			out[key] = out.get(key, 0) + flt(r.actual_qty)
	for key, qty in losses.written_off(since).items():
		out[key] = out.get(key, 0) + qty
	return out


def _by_tag(groups):
	"""{rule: pieces sold with its own Shelf Tag since its shelves were last worked out}."""
	out = {}
	since = {}
	for key, rs in groups.items():
		if any(r.tag for r in rs) and (at := max((r.settled_at for r in rs if r.settled_at), default=None)):
			since[key] = get_datetime(at)
	if since:
		sales = _sales({w for _i, w in since}, min(since.values()))
		for key, at in since.items():
			mine = [s for s in sales if (s.item_code, s.warehouse) == key and s.at > at]
			out |= losses.tagged(groups[key], mine)
	return out


def _learned(rules):
	"""The shelves whose WMS Settings let their share of the sales be learned."""
	shelves = {r.warehouse for r in rules if flt(r.taken_qty) > 0}
	return (
		{lv for lv, s in _settings_of(shelves).items() if cint(s.get("learn_shelves"))} if shelves else set()
	)


def work_out(items=None, lock=False):
	"""Every shelf rule of these items (all without) with `place`, its till warehouse, and `qty`, the estimate of what is
	on the shelf now. An item's shelves are worked out together: a sale comes off the shelf whose tag was scanned, else
	off all of them as learned from the checks, else off the first that still has some."""
	rules = _rules(items, lock=lock)
	place = till_places({r.warehouse for r in rules})
	rules = [r for r in rules if r.warehouse in place]
	if any(r.tag for r in rules):
		on = till_places({r.warehouse for r in rules if r.tag}, "enable_shelf_tags")
		for r in rules:
			r.tag = r.tag if r.warehouse in on else None
	groups = {}
	for r in rules:
		r.place = place[r.warehouse]
		groups.setdefault((r.item_code, r.place), []).append(r)
	now = _on_floor({i for i, _w in groups}, {w for _i, w in groups})
	arrived = _arrived(
		{k: max((r.settled_at for r in rs if r.settled_at), default=None) for k, rs in groups.items()}
	)
	by_tag, learned = _by_tag(groups), _learned(rules)
	for key, rs in groups.items():
		here = max(now.get(key, 0), 0)
		settled = max((r for r in rs if r.settled_at), key=lambda r: r.settled_at, default=None)
		if settled is None:  # nobody checked yet: as planned, the first shelf full first
			left = here
			for r in rs:
				r.qty = min(left, flt(r.max_qty))
				left -= r.qty
			continue
		sold = max(flt(settled.floor_qty) + arrived.get(key, 0) - here, 0)
		for r in rs:
			known = min(by_tag.get(r.name, 0), sold)
			r.qty = flt(max(flt(r.shelf_qty) - known, 0), 6)
			sold -= known
		losses.spread(sold, rs, any(r.warehouse in learned for r in rs))
	return rules


def settle(item_code, change):
	"""Store what an item's shelves have now, after `change(rule)` put in what was counted or brought."""
	rules = work_out({item_code}, lock=True)
	stock = _on_floor({item_code}, {r.place for r in rules})
	now = now_datetime()
	for r in rules:
		values = change(r) or {}
		more = {}
		if "qty" in values and not values.get("checked"):
			more["seen_qty"] = flt(r.seen_qty) + flt(values["qty"]) - r.qty  # a refill
		elif "qty" in values:
			more = {"checked_at": now, "seen_qty": flt(values["qty"])}
			if (
				r.checked_at
			):  # what this shelf really gave since the last check; earlier days count half as much
				gave = max(flt(r.seen_qty) - flt(values["qty"]), 0)
				old = flt(r.taken_qty) / (1 if getdate(r.checked_at) == getdate(now) else 2)
				more["taken_qty"] = flt(old + gave, 6)
		frappe.db.set_value(
			"Refill Rule",
			r.name,
			{
				"shelf_qty": max(flt(values.get("qty", r.qty)), 0),
				"floor_qty": stock.get((item_code, r.place), 0),
				"settled_at": now,
				**more,
			},
			update_modified=False,
		)


def shelf_items(levels):
	"""{shelf: its rules with `qty`} for the map and its lists."""
	place = till_places(levels)
	if not place:
		return {}
	items = {r.item_code for r in _rules(levels=place)}
	out = {}
	for r in work_out(items) if items else []:
		if r.warehouse in place:
			out.setdefault(r.warehouse, []).append(r)
	return out


# ── sales ──


def _sales(places, since, until=None):
	"""What the tills of these warehouses sold (returns are negative), newest first. A POS Invoice counts when it is
	made, not again in the Sales Invoice that ERPNext makes from it at closing."""
	# ponytail: a Product Bundle counts under its own code, which is on no shelf
	if not places:
		return []
	params = {"places": tuple(set(places)), "since": since, "until": until or "9999-12-31"}
	one = """
		SELECT i.item_code, i.item_name, i.stock_uom AS uom, i.warehouse, i.stock_qty AS qty,
			i.base_net_amount AS amount, i.barcode, p.wt_shelf_tags AS tags, p.name AS voucher, TIMESTAMP(p.posting_date, p.posting_time) AS at
		FROM `tab{0} Item` i JOIN `tab{0}` p ON p.name = i.parent
		WHERE p.docstatus = 1 AND i.warehouse IN %(places)s AND p.posting_date >= DATE(%(since)s) AND {1}
			AND TIMESTAMP(p.posting_date, p.posting_time) > %(since)s
			AND TIMESTAMP(p.posting_date, p.posting_time) <= %(until)s
	"""
	invoice = one.format("Sales Invoice", "p.update_stock = 1 AND IFNULL(p.is_consolidated, 0) = 0")
	# two fixed texts put together: nothing here comes from the caller
	return frappe.db.sql(  # nosemgrep
		f"{invoice} UNION ALL {one.format('POS Invoice', '1 = 1')} ORDER BY at DESC", params, as_dict=True
	)


def _per_shelf(rows, levels):
	"""Each sale with the shelves it is put down to, [(row, {shelf: qty})]: the one whose tag was scanned, else all as
	learned from the checks, else the first that still has some."""
	rules, first = {}, {}
	worked = [r for r in work_out({s.item_code for s in rows}) if r.warehouse in levels] if rows else []
	learned = _learned(worked)
	for r in worked:
		key = (r.item_code, r.place)
		rules.setdefault(key, []).append(r)
		if key not in first or (not first[key].qty and r.qty):
			first[key] = r
	out = []
	for s in rows:
		key, got = (s.item_code, s.warehouse), {}
		if key in rules:
			shelf_of = {r.name: r.warehouse for r in rules[key]}
			got = {shelf_of[n]: q for n, q in losses.tagged(rules[key], [s]).items()}
			if rest := flt(s.qty) - sum(got.values()):
				shares = {r.warehouse: flt(r.taken_qty) for r in rules[key] if r.warehouse in learned}
				shares = shares if sum(shares.values()) else {first[key].warehouse: 1}
				for lv, share in shares.items():
					if share:
						got[lv] = got.get(lv, 0) + rest * share / sum(shares.values())
		out.append((s, got))
	return out


def _shelves_under(warehouse, flag):
	"""{shelf: till warehouse} under `warehouse`, where `flag` is on and the user may look."""
	from warehouse_management.api.warehouse_3d import (
		_levels_under,
		_permitted_warehouses,
		_require_view_permission,
	)

	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	allowed = _permitted_warehouses()
	levels = [lv.name for lv in _levels_under(warehouse) if lv.name in allowed]
	place = till_places(levels, flag)
	if not place and not any(cint(s.get(flag)) for s in _settings_of([warehouse, *levels]).values()):
		label = frappe.get_meta("WMS Settings").get_label(flag)
		frappe.throw(_("{0} is not ticked in WMS Settings here.").format(_(label)), frappe.PermissionError)
	return place


def _sees_amounts(warehouse):
	from warehouse_management.api.insights import can_see_value

	return can_see_value(settings_for(warehouse))


def _money(amount, warehouse):
	import erpnext

	company = frappe.get_cached_value("Warehouse", warehouse, "company")
	return fmt_money(amount, 0, erpnext.get_company_currency(company))


def sales_look(place, since, value_at=None):
	"""The sales after `since` on these shelves ({shelf: till warehouse}) and the numbers of today."""
	now = now_datetime()
	today = _sales(place.values(), f"{nowdate()} 00:00:00", now)
	today = [r for r in today if r.at <= now]
	new = [r for r in today if r.at > get_datetime(since)]
	shelf = {id(r): max(got, key=got.get) for r, got in _per_shelf(new[:30], place) if got}
	out = {
		"now": str(now),
		"count": sum(flt(r.qty) for r in today if flt(r.qty) > 0),
		"moves": [
			{
				"levels": [shelf[id(r)]] if id(r) in shelf else [],
				"text": f"{r.item_name or r.item_code} \u00d7 {flt(r.qty):g}",
				"label": _("Sold") if flt(r.qty) > 0 else _("Returned"),
				"at": str(r.at),
			}
			for r in new[:30]
		],
	}
	if value_at and _sees_amounts(value_at):
		out["amount"] = _money(sum(flt(r.amount) for r in today), value_at)
	return out


@frappe.whitelist()
def get_live(warehouse: str, since: str | None = None):
	"""For the strip over the map: today's sales, and what was sold after `since` (a time this returned before)."""
	place = _shelves_under(warehouse, "enable_live_sales")
	start = get_datetime(since) if since else frappe.utils.add_to_date(now_datetime(), minutes=-10)
	return sales_look(place, start, warehouse)


def sales_view(levels, level_of, settings):
	"""Colour By > Sales: how much each shelf sold in the period."""
	from warehouse_management.api.insights import HEAT, can_see_value

	days = cint(settings.get("sales_days")) or 30
	place = till_places([lv.name for lv in levels])
	rows = _sales(place.values(), f"{add_days(nowdate(), -days)} 00:00:00")
	sold = {}
	for r, got in _per_shelf(rows, place):
		for lv, qty in got.items():
			s = sold.setdefault(lv, [0, 0])
			s[0] += qty
			s[1] += flt(r.amount) * qty / flt(r.qty)
	top = max((s[1] for s in sold.values()), default=0) or 1
	money = can_see_value(settings)
	names = (_("Sold least"), _("Little"), _("Some"), _("Much"), _("Best sellers"))
	return list(zip(HEAT, names, strict=True)), {
		lv: [
			min(max(int(amount / top * 5), 0), 4),
			_("{0} sold in {1} days").format(f"{flt(qty, 1):g}", days)
			+ (f" · {_money(amount, lv)}" if money else ""),
		]
		for lv, (qty, amount) in sold.items()
	} | {lv: [0, _("Nothing sold in {0} days").format(days)] for lv in place if lv not in sold}


# ── what is missing ──


def _behind(rules):
	"""{(item, shelf): [free stock elsewhere it can be refilled from]}, biggest first."""
	from warehouse_management.api.refill import _add_batches, _stock, reachable

	stock = _stock({r.item_code for r in rules})
	_add_batches([b for b in stock if b.has_batch_no])
	shelves = {r.warehouse for r in _rules({r.item_code for r in rules})}
	near = reachable({r.warehouse for r in rules}, {b.level for b in stock})
	out = {}
	for r in rules:
		found = []
		for b in stock:
			if (
				b.item_code != r.item_code
				or b.rejected
				or b.level in shelves
				or not near(r.warehouse, b.level)
			):
				continue
			free = min(b.free, sum(max(lot.free, 0) for lot in b.batches)) if b.has_batch_no else b.free
			if free > 0:
				found.append(frappe._dict(level=b.level, tote=b.tote, qty=free))
		out[r.item_code, r.warehouse] = sorted(found, key=lambda b: -b.qty)
	return out


def _gap(rule, behind):
	"""0 fine, 1 low, 2 gone here but in stock behind, 3 gone and nothing behind."""
	if rule.qty > flt(rule.min_qty):
		return 0
	if rule.qty > 0:
		return 1
	return 2 if behind else 3


def gaps_view(levels, level_of, settings):
	"""Colour By > Missing from Shelves."""
	rules = [r for rs in shelf_items([lv.name for lv in levels]).values() for r in rs]
	return _paint(rules, _behind(rules))


def _paint(rules, behind):
	legend = [
		(GREEN, _("Enough on the shelf")),
		(GREY, _("Sold out everywhere")),
		(AMBER, _("Low")),
		(RED, _("Gone, but in stock behind")),
	]
	rank = {0: 0, 3: 1, 1: 2, 2: 3}
	out, names = {}, {}
	for r in rules:
		state = rank[_gap(r, behind[r.item_code, r.warehouse])]
		if state:
			names.setdefault(r.warehouse, []).append(r.item_name or r.item_code)
		out[r.warehouse] = [max(state, out.get(r.warehouse, [0])[0]), ""]
	for lv, texts in names.items():
		out[lv][1] = ", ".join(texts[:3]) + (f" +{len(texts) - 3}" if len(texts) > 3 else "")
	return legend, out


def _where(levels):
	"""{level: "Floor > Zone > Slot"} and the keys the map needs to go there."""
	from warehouse_management.api.warehouse_3d import _locate

	out = {}
	for lv, w in _locate(list(levels)).items():
		text = " \u203a ".join(p for p in (w["floor_name"], *w["zone_path"], w["slot_label"]) if p)
		out[lv] = frappe._dict(floor=w["floor"], slot=w["slot"], text=text or lv)
	return out


@frappe.whitelist()
def get_gaps(warehouse: str):
	"""What is gone from its shelf, or nearly, and where there is more of it."""
	place = _shelves_under(warehouse, "enable_shelf_gaps")
	rules = [r for rs in shelf_items(list(place)).values() for r in rs]
	behind = _behind(rules)
	legend, colors = _paint(rules, behind)
	due = [(_gap(r, behind[r.item_code, r.warehouse]), r) for r in rules]
	due = sorted((d for d in due if d[0]), key=lambda d: ({2: 0, 1: 1, 3: 2}[d[0]], d[1].item_name or ""))
	where = _where({r.warehouse for _g, r in due} | {b[0].level for b in behind.values() if b})
	rows = []
	for gap, r in due:
		more = behind[r.item_code, r.warehouse]
		at = where[r.warehouse]
		text = f"{at.text}: " + (_("gone") if gap > 1 else _("{0} left").format(f"{r.qty:g}"))
		if more:
			text += ". " + _("{0} in {1}").format(f"{sum(b.qty for b in more):g}", where[more[0].level].text)
		else:
			text += ". " + _("None in the stockroom")
		rows.append(
			{
				"title": r.item_name or r.item_code,
				"text": text,
				"warehouse": r.warehouse,
				"floor": at.floor,
				"slot": at.slot,
				"bad": gap == 2,
			}
		)
	gone = sum(g == 2 for g, _r in due)
	return {
		"rows": rows,
		"note": _("{0} gone from the shelf but in stock behind.").format(gone) if rows else None,
		"none": _("Every shelf has what it should."),
		"legend": [{"color": c, "label": t} for c, t in legend],
		"levels": colors,
	}


@frappe.whitelist()
def get_sizes(warehouse: str):
	"""Each item with variants as a grid: sizes (or whatever Size Attribute says) across, the other attributes down,
	with what the shelves and the stockroom have of each."""
	place = _shelves_under(warehouse, "enable_size_grid")
	rules = [r for rs in shelf_items(list(place)).values() for r in rs]
	behind = _behind(rules)
	size = settings_for(warehouse).get("size_attribute") or "Size"
	order = {
		v: i
		for i, v in enumerate(
			frappe.get_all("Item Attribute Value", {"parent": size}, pluck="attribute_value", order_by="idx")
		)
	}
	items = {r.item_code for r in rules}
	names = {
		i.name: i
		for i in frappe.get_all(
			"Item", {"name": ["in", list(items) or [""]], "variant_of": ["is", "set"]}, ["name", "variant_of"]
		)
	}
	attributes = {}
	for a in frappe.get_all(
		"Item Variant Attribute",
		{"parent": ["in", list(names) or [""]], "parenttype": "Item"},
		["parent", "attribute", "attribute_value"],
		order_by="idx",
	):
		attributes.setdefault(a.parent, {})[a.attribute] = a.attribute_value
	grids = {}
	for r in rules:
		mine = attributes.get(r.item_code, {})
		if size not in mine:
			continue
		line = " · ".join(v for k, v in mine.items() if k != size)
		g = grids.setdefault(names[r.item_code].variant_of, frappe._dict(cols=set(), lines={}))
		g.cols.add(mine[size])
		cell = g.lines.setdefault(line, {}).setdefault(
			mine[size], {"shelf": 0, "behind": 0, "warehouse": r.warehouse}
		)
		cell["shelf"] += r.qty
		cell["behind"] = max(cell["behind"], sum(b.qty for b in behind[r.item_code, r.warehouse]))
	where = _where({c["warehouse"] for g in grids.values() for ln in g.lines.values() for c in ln.values()})
	rows = []
	for template, g in grids.items():
		cols = sorted(g.cols, key=lambda c: (order.get(c, len(order)), c))
		gone = 0
		for cells in g.lines.values():
			for c in cells.values():
				c.update(floor=where[c["warehouse"]].floor, slot=where[c["warehouse"]].slot)
				gone += not c["shelf"] and c["behind"] > 0
		title = frappe.get_cached_value("Item", template, "item_name") or template
		rows.append(
			{
				"title": title,
				"text": _("{0} missing from the shelf").format(gone)
				if gone
				else _("Every one is on the shelf"),
				"missing": gone,
				"grid": {"cols": cols, "lines": [{"label": k, "cells": v} for k, v in g.lines.items()]},
			}
		)
	rows.sort(key=lambda r: (-r["missing"], r["title"]))
	return {
		"rows": rows,
		"note": _("On the shelf / in stock behind. Click a number to go to its shelf.") if rows else None,
		"none": _("No items with the attribute {0} have a Refill Rule here.").format(size),
	}


# ── checking a shelf (WMS Scan) ──


@frappe.whitelist()
def suggest_checks(warehouse: str | None = None):
	"""The shelves to check next: where goods stopped selling, never checked, where most goes missing, then the longest
	ago."""
	from warehouse_management.api.warehouse_3d import _floor_bounds, _permitted_warehouses

	frappe.has_permission("Refill Rule", "read", throw=True)
	allowed = _permitted_warehouses()
	place = till_places({r.warehouse for r in _rules()} & allowed)
	if warehouse:
		b = _floor_bounds(warehouse)
		inside = set(frappe.get_all("Warehouse", {"lft": [">=", b.lft], "rgt": ["<=", b.rgt]}, pluck="name"))
		place = {lv: w for lv, w in place.items() if lv in inside}
	oldest = {}
	for r in _rules(levels=place):
		at = str(r.checked_at or "")
		oldest[r.warehouse] = min(at, oldest.get(r.warehouse, at))
	watched = {lv: s for lv, s in _settings_of(place).items() if cint(s.get("enable_loss_watch"))}
	why, risk, stopped = {}, {}, set()
	if watched:
		rules = [r for rs in shelf_items(list(watched)).values() for r in rs]
		why = {
			r.warehouse: _("{0} stopped selling").format(r.item_name or r.item_code)
			for r, *_x in losses.quiet(rules)
		}
		stopped = set(why)
		yesterday = str(add_days(now_datetime(), -1))
		lost = losses.lost_by_shelf(watched, max(cint(s.get("loss_days")) or 90 for s in watched.values()))
		risk = {lv: -value for lv, (_q, value) in lost.items() if oldest.get(lv, "") < yesterday}
		for lv in risk:
			why.setdefault(lv, _("Goods went missing here"))
	order = sorted(
		oldest.items(), key=lambda x: (x[0] not in stopped, bool(x[1]), risk.get(x[0], 0), x[1], x[0])
	)[:CHECKS]
	where = _where([lv for lv, _at in order])
	return [
		{
			"warehouse": lv,
			"place": where[lv].text,
			"checked": pretty_date(at) if at else None,
			"why": why.get(lv),
		}
		for lv, at in order
	]


@frappe.whitelist()
def get_shelf(warehouse: str):
	"""What belongs on one shelf. The estimate is not told to the one who counts."""
	frappe.has_permission("Refill Rule", "read", throw=True)
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	if not till_places([warehouse]):
		frappe.throw(
			_("{0} is not a shelf of a shop that sells from a till.").format(frappe.bold(warehouse)),
			title=_("Not a shelf"),
		)
	return [
		{"item_code": r.item_code, "item_name": r.item_name, "uom": r.stock_uom}
		for r in _rules(levels=[warehouse])
	]


@frappe.whitelist(methods=["POST"])
def check_shelf(warehouse: str, counts: str | dict):
	"""Record what is really on a shelf: {item: qty}. Only the shelf's share changes, never ERPNext's stock. Returns the
	items whose shelves now hold more than ERPNext says the shop floor has (those need a real count), and what was
	missing, to be given a reason."""
	return record_counts(warehouse, counts)


def record_counts(warehouse, counts, device=None):
	from warehouse_management.api.move import can_move

	if not can_move():
		frappe.throw(_("You need the right to make Stock Entries to check a shelf."), frappe.PermissionError)
	expected = {r["item_code"] for r in get_shelf(warehouse)}
	counts = json.loads(counts) if isinstance(counts, str) else counts
	if not counts or set(counts) - expected:
		frappe.throw(_("Count the items that belong on this shelf."))
	for qty in counts.values():
		if not isinstance(qty, int | float) or qty < 0:
			frappe.throw(_("Qty cannot be negative."))
	too_many, short = [], []

	def change(r, qty):
		if r.warehouse != warehouse:
			return None
		found = losses.record(r, qty, device)
		if found and found.difference < 0:
			short.append(
				{"name": found.name, "item_name": r.item_name or r.item_code, "missing": -found.difference}
			)
		return {"qty": qty, "checked": 1}

	for item, qty in sorted(counts.items()):  # always in one order, so two checks cannot lock each other
		settle(item, lambda r, qty=qty: change(r, qty))
		rules = work_out({item})
		place = next(r.place for r in rules if r.warehouse == warehouse)
		on_shelves = sum(r.qty for r in rules if r.place == place)
		book = _on_floor({item}, {place}).get((item, place), 0)
		if on_shelves > book:
			too_many.append({"item_code": item, "shelves": on_shelves, "book": book})
	return {"too_many": too_many, "short": short, "reasons": losses.reasons_at(warehouse) if short else []}
