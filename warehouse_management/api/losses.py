"""Which shelf a sold piece came from, and what left without being sold.

A till says what was sold, not from which shelf, and it never sees a theft. Three things tell: a Shelf Tag scanned at
the till names the shelf; each shelf check shows what every shelf really gave (learned) and what is missing (kept as a
Shelf Check); and goods that always sold and suddenly do not are probably gone. Sensors and gates report through
api/devices.py. Every part has its own checkbox in WMS Settings."""

import json
import math

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_datetime, getdate, nowdate

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
)

DOCTYPE, TAG = "Shelf Check", "SH-"
QUIET_DAYS = 28  # what an item's usual pace is worked out from
QUIET_SALES = 5  # with fewer sales nothing can be said
QUIET_CHANCE = 0.02  # so unlikely that it is only chance
SCALE = ("#fde68a", "#fbbf24", "#f97316", "#dc2626")  # little to much


# ── the shelf a sale came from ──


def tagged(rules, sales):
	"""{rule: pieces its tag was scanned for}, from the `sales` rows (api/shop.py) of the same items."""
	shelf = {r.tag: r for r in rules if r.tag}
	out, pots = {}, {}
	if not shelf:
		return out
	for s in sales:
		left = flt(s.qty)
		if left <= 0:
			continue
		if r := shelf.get(s.barcode):
			if (r.item_code, r.place) == (s.item_code, s.warehouse):
				out[r.name] = out.get(r.name, 0) + left
			continue
		if not s.tags:
			continue
		if s.voucher not in pots:
			pots[s.voucher] = _counts(s.tags)
		pot = pots[s.voucher]
		for tag, n in list(pot.items()):
			r = shelf.get(tag)
			if not r or (r.item_code, r.place) != (s.item_code, s.warehouse):
				continue
			take = min(n, left)  # the cashier may have lowered the quantity after the scans
			if take > 0:
				out[r.name] = out.get(r.name, 0) + take
				pot[tag], left = n - take, left - take
	return out


def _counts(text):
	"""The tags a till wrote down, {tag: scans}. The field comes from a browser: anything odd counts for nothing."""
	try:
		found = json.loads(text)
	except ValueError:
		return {}
	if not isinstance(found, dict):
		return {}
	return {str(k): n for k, n in found.items() if isinstance(n, int | float) and 0 < n < 1e6}


def spread(sold, rules, learned):
	"""Take `sold` off the shelves of one item: in the proportion the checks showed when that is `learned`, else the
	first shelf until it is empty, then the next. Pieces stay whole."""
	if learned and sum(max(flt(r.taken_qty), 0) for r in rules):
		whole = sold == int(sold)
		while sold > 1e-6:
			live = [r for r in rules if r.qty > 0]
			total = sum(flt(r.taken_qty) for r in live)
			if not live or not total:
				break
			run = given = 0
			for r in live:
				run += sold * flt(r.taken_qty) / total
				share = (math.floor(run + 0.5) if whole else run) - given
				given += share
				r.want = min(share, r.qty)
			for r in live:
				r.qty = flt(r.qty - r.want, 6)
				sold = flt(sold - r.want, 6)
	for r in rules:
		take = min(r.qty, sold)
		r.qty, sold = flt(r.qty - take, 6), sold - take


@frappe.whitelist()
def has_tags(warehouse: str):
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	return bool(cint(settings_for(warehouse).get("enable_shelf_tags")))


@frappe.whitelist(methods=["POST"])
def make_tag(rule: str):
	"""The barcode of an item on one shelf: made once, and known to the till as a barcode of the item."""
	doc = frappe.get_doc("Refill Rule", rule)
	doc.check_permission("write")
	if not cint(settings_for(doc.warehouse).get("enable_shelf_tags")):
		frappe.throw(_("Shelf Tags are not ticked in WMS Settings here."), frappe.PermissionError)
	item = frappe.get_doc("Item", doc.item_code)
	if doc.tag and any(b.barcode == doc.tag for b in item.barcodes):
		return doc.tag
	item.check_permission("write")
	tag = doc.tag or TAG + frappe.generate_hash(length=8).upper()
	item.append("barcodes", {"barcode": tag})
	item.save()
	doc.db_set("tag", tag, update_modified=False)
	return tag


# ── what a check found missing ──


def record(rule, counted, device=None):
	"""Keep the difference between what was expected on a shelf and what is there. The first check of a shelf only sets
	where it starts: before that nothing was known."""
	settings = settings_for(rule.warehouse)
	difference = flt(flt(counted) - rule.qty, 6)
	if not rule.checked_at or not difference or not cint(settings.get("enable_loss_watch")):
		return None
	rate = frappe.db.get_value(
		"Bin", {"item_code": rule.item_code, "warehouse": rule.place}, "valuation_rate"
	)
	doc = frappe.get_doc(
		doctype=DOCTYPE,
		item_code=rule.item_code,
		warehouse=rule.warehouse,
		till_warehouse=rule.place,
		expected=rule.qty,
		counted=counted,
		difference=difference,
		value=difference * flt(rate),
		reason=_reasons(settings)[0] if difference < 0 else None,
		device=device,
	).insert(ignore_permissions=True)  # the caller may check shelves; nobody writes these by hand
	return doc


def _reasons(settings):
	return fieldnames(settings.get("loss_reasons")) or [_("Not known")]


def reasons_at(warehouse):
	return _reasons(settings_for(warehouse))


@frappe.whitelist(methods=["POST"])
def set_reason(name: str, reason: str):
	"""Why it is missing: by the one who checked, or a Stock Manager."""
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.owner != frappe.session.user:
		frappe.only_for(("Stock Manager", "System Manager"))
	if reason not in reasons_at(doc.warehouse):
		frappe.throw(_("Choose one of the reasons in WMS Settings."))
	doc.db_set("reason", reason)


def _found(place, days):
	"""The checks of these shelves in the period."""
	return frappe.get_all(
		DOCTYPE,
		{"warehouse": ["in", list(place) or [""]], "creation": [">=", add_days(nowdate(), -days)]},
		["name", "item_code", "item_name", "warehouse", "till_warehouse", "difference", "value", "reason", "stock_entry", "creation"],
		order_by="creation",
	)  # fmt: skip


def _missing(checks):
	"""{(item, till warehouse): its checks}, where more is missing than turned up. Pieces that only stand on another
	shelf cancel out, so they are no loss."""
	groups = {}
	for c in checks:
		groups.setdefault((c.item_code, c.till_warehouse), []).append(c)
	return {k: cs for k, cs in groups.items() if sum(flt(c.difference) for c in cs) < 0}


def lost_by_shelf(place, days):
	out = {}
	for checks in _missing(_found(place, days)).values():
		for c in checks:
			if flt(c.difference) < 0:
				lost = out.setdefault(c.warehouse, [0, 0])
				lost[0] -= flt(c.difference)
				lost[1] -= flt(c.value)
	return out


def losses_view(levels, level_of, settings):
	"""Colour By > Losses."""
	from warehouse_management.api.insights import can_see_value
	from warehouse_management.api.shop import GREEN, _money, till_places

	days, money = cint(settings.get("loss_days")) or 90, can_see_value(settings)
	place = till_places([lv.name for lv in levels])
	lost = lost_by_shelf(place, days)
	top = max((v for _q, v in lost.values()), default=0) or 1
	names = (_("A little"), _("Some"), _("Much"), _("Most is lost here"))
	return [(GREEN, _("Nothing missing")), *zip(SCALE, names, strict=True)], {
		lv: [
			1 + min(max(int(value / top * 4), 0), 3),
			_("{0} missing in {1} days").format(f"{qty:g}", days)
			+ (f" · {_money(value, lv)}" if money else ""),
		]
		for lv, (qty, value) in lost.items()
	} | {lv: [0, _("Nothing missing in {0} days").format(days)] for lv in place if lv not in lost}


# ── goods that suddenly stopped selling ──


def quiet(rules):
	"""The rules whose item sold steadily and then stopped, though there should be some on the shelf: [(rule, sales a day,
	days without one)]. Only days on which the till sold anything count, so a closed shop raises no alarm."""
	from warehouse_management.api.shop import _sales

	shelves = {}
	for r in rules:
		key = (r.item_code, r.place)
		if r.qty > 0 and (key not in shelves or r.qty > shelves[key].qty):
			shelves[key] = r
	if not shelves:
		return []
	open_days, sold, today = {}, {}, getdate(nowdate())
	for s in _sales({w for _i, w in shelves}, f"{add_days(nowdate(), -QUIET_DAYS)} 00:00:00"):
		if flt(s.qty) <= 0:
			continue
		day = getdate(s.at)
		open_days.setdefault(s.warehouse, set()).add(day)
		if (s.item_code, s.warehouse) in shelves:
			sold.setdefault((s.item_code, s.warehouse), []).append(day)
	out = []
	for key, days in sold.items():
		if len(days) < QUIET_SALES:
			continue
		first, last, shelf = min(days), max(days), shelves[key]
		since = (
			max(last, getdate(shelf.checked_at)) if shelf.checked_at else last
		)  # somebody looked: all is well
		active = [d for d in open_days[key[1]] if first <= d <= last]
		still = len([d for d in open_days[key[1]] if since < d < today])  # today is not over yet
		pace = len(days) / len(active)
		if still and math.exp(-pace * still) < QUIET_CHANCE:
			out.append((shelf, pace, still))
	return sorted(out, key=lambda q: -q[1] * q[2])


# ── the list on the map ──


@frappe.whitelist()
def get_losses(warehouse: str):
	"""Goods to look at now, then what the checks found missing, the most valuable first."""
	from warehouse_management.api.shop import _money, _sees_amounts, _shelves_under, _where, shelf_items

	place = _shelves_under(warehouse, "enable_loss_watch")
	settings = settings_for(warehouse)
	days, money = cint(settings.get("loss_days")) or 90, _sees_amounts(warehouse)
	look = quiet([r for rs in shelf_items(list(place)).values() for r in rs])
	missing = _missing(_found(place, days))
	worst = {key: min(checks, key=lambda c: flt(c.difference)).warehouse for key, checks in missing.items()}
	where = _where({r.warehouse for r, _p, _d in look} | set(worst.values()))
	rows = [
		{
			"title": r.item_name or r.item_code,
			"text": _(
				"{0}: usually {1} sale(s) a day, none for {2} days. Look whether it is still there."
			).format(where[r.warehouse].text, f"{round(pace, 1):g}", still),
			"warehouse": r.warehouse,
			"floor": where[r.warehouse].floor,
			"slot": where[r.warehouse].slot,
			"bad": 1,
		}
		for r, pace, still in look
	]
	may_write_off = frappe.has_permission("Stock Entry", "create")
	if not {"Stock Manager", "System Manager"} & set(frappe.get_roles()):
		may_write_off = False
	total = 0
	for key, checks in sorted(missing.items(), key=lambda m: sum(flt(c.value) for c in m[1])):
		qty, value = (-sum(flt(c[f]) for c in checks) for f in ("difference", "value"))
		total += value
		why = {}
		for c in checks:
			if flt(c.difference) < 0:
				why[c.reason] = why.get(c.reason, 0) - flt(c.difference)
		at = where[worst[key]]
		text = _("{0} missing since {1}").format(f"{qty:g}", formatdate(getdate(checks[0].creation)))
		text += f" ({', '.join(f'{n:g} {r}' for r, n in sorted(why.items(), key=lambda w: -w[1]) if r)})"
		text += f". {at.text}" + (f". {_money(value, worst[key])}" if money else "")
		row = {
			"title": checks[0].item_name or key[0],
			"text": text,
			"warehouse": worst[key],
			"floor": at.floor,
			"slot": at.slot,
		}
		if may_write_off and _open_qty(checks) > 0:
			row["do"] = {
				"label": _("Write off"),
				"ask": _("Make a draft Stock Entry that takes these out of the books?"),
				"method": "losses.write_off",
				"args": {"warehouse": warehouse, "item_code": key[0], "till_warehouse": key[1]},
			}
		rows.append(row)
	note = _("What shelf checks found missing in the last {0} days.").format(days)
	if money and total:
		note += " " + _("Together {0}.").format(_money(total, warehouse))
	legend, colors = losses_view([frappe._dict(name=lv) for lv in place], None, settings)
	return {
		"rows": rows,
		"note": note if rows else None,
		"none": _("Nothing is missing. Check the shelves in turn, so that it stays true."),
		"legend": [{"color": c, "label": t} for c, t in legend],
		"levels": colors,
	}


def _not_written_off(checks, drafts=True):
	"""The checks without a Stock Entry; `drafts` counts one that is not submitted yet."""
	used = {c.stock_entry for c in checks if c.stock_entry}
	alive = set(
		frappe.get_all(
			"Stock Entry",
			{"name": ["in", list(used) or [""]], "docstatus": ["in", [0, 1] if drafts else [1]]},
			pluck="name",
		)
	)
	return [c for c in checks if c.stock_entry not in alive]


def still_missing(items):
	"""{(item, till warehouse): what the checks did not find and ERPNext still counts}, where Losses are on."""
	from warehouse_management.api.shop import _rules, _settings_of, till_places

	place = till_places({r.warehouse for r in _rules(items)}, "enable_loss_watch")
	if not place:
		return {}
	days = max(cint(s.get("loss_days")) or 90 for s in _settings_of(place).values())
	checks = [c for c in _found(place, days) if c.item_code in items]
	open_ = {k: _not_written_off(cs, drafts=False) for k, cs in _missing(checks).items()}
	return {k: flt(-sum(flt(c.difference) for c in cs), 6) for k, cs in open_.items()}


def _open_qty(checks):
	return flt(-sum(flt(c.difference) for c in _not_written_off(checks)), 6)


@frappe.whitelist(methods=["POST"])
def write_off(warehouse: str, item_code: str, till_warehouse: str):
	"""A draft Material Issue of what is missing. Somebody looks at it and submits it in ERPNext."""
	from warehouse_management.api.shop import _shelves_under

	frappe.only_for(("Stock Manager", "System Manager"))
	place = _shelves_under(warehouse, "enable_loss_watch")
	days = cint(settings_for(warehouse).get("loss_days")) or 90
	frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": till_warehouse}, "name", for_update=True)
	checks = _not_written_off(_missing(_found(place, days)).get((item_code, till_warehouse), []))
	qty = flt(-sum(flt(c.difference) for c in checks), 6)
	if qty <= 0:
		frappe.throw(_("Nothing of {0} is left to write off.").format(frappe.bold(item_code)))
	entry = frappe.get_doc(
		doctype="Stock Entry",
		stock_entry_type="Material Issue",
		company=frappe.get_cached_value("Warehouse", till_warehouse, "company"),
		remarks=_("Missing from the shelves: {0}").format(", ".join(sorted({c.warehouse for c in checks}))),
		items=[{"item_code": item_code, "qty": qty, "s_warehouse": till_warehouse}],
	).insert()
	for c in checks:
		frappe.db.set_value(DOCTYPE, c.name, "stock_entry", entry.name, update_modified=False)
	return {
		"message": _("Draft {0} is made. Look at it, then submit it.").format(entry.name),
		"link": entry.get_url(),
	}


def written_off(since):
	"""{(item, till warehouse): what a write-off took out of the books after `since`}: no sale, and the shelves had it
	counted already."""
	entries = frappe.get_all(
		DOCTYPE,
		{"item_code": ["in", list({i for i, _w in since})], "stock_entry": ["is", "set"]},
		pluck="stock_entry",
		distinct=True,
	)
	out = {}
	for r in frappe.get_all(
		"Stock Ledger Entry",
		{
			"voucher_type": "Stock Entry",
			"voucher_no": ["in", entries or [""]],
			"actual_qty": ["<", 0],
			"is_cancelled": 0,
		},
		["item_code", "warehouse", "actual_qty", "creation"],
	):
		key = (r.item_code, r.warehouse)
		if key in since and get_datetime(r.creation) > since[key]:
			out[key] = out.get(key, 0) + flt(r.actual_qty)
	return out
