"""Stock that belongs to a client (3PL): whose it is, what keeping and handling it costs them, and a private page where
the client sees their own stock and nothing else.

A stock line belongs to the client of its location (Stock Belongs To on the level, or the nearest warehouse above it),
else to the client of its item. Each part has its own checkbox in WMS Settings, off by default."""

import hashlib
import secrets

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_days, add_to_date, cint, date_diff, flt, formatdate, getdate, now_datetime

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.replay import stock_on
from warehouse_management.api.warehouse_3d import _locate, kg_per_unit, totes_at
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _areas(company, flag, warehouse=None):
	"""{leaf warehouse: (the level it stands on, the client of its place)} where `flag` is ticked."""
	b = (
		frappe.db.get_value("Warehouse", warehouse, ["lft", "rgt"], as_dict=True)
		if warehouse
		else frappe._dict(lft=0, rgt=10**9)
	)
	rows = frappe.get_all(
		"Warehouse",
		{"company": company, "lft": [">=", b.lft], "rgt": ["<=", b.rgt], "is_group": 0},
		["name", "lft", "rgt", "wt_warehouse_type"],
	)
	place = {r.name: r for r in rows if r.wt_warehouse_type != "Tote"}
	on = set(_where_enabled(list(place), lambda s: cint(s.get(flag))))
	owned = frappe.get_all(
		"Warehouse",
		{"company": company, "wt_client": ["is", "set"]},
		["lft", "rgt", "wt_client"],
		order_by="lft desc",
	)
	client = {
		n: next((o.wt_client for o in owned if o.lft <= w.lft and o.rgt >= w.rgt), None)
		for n, w in place.items()
		if n in on
	}
	return {n: (n, c) for n, c in client.items()} | {
		tote: (lv, client[lv]) for tote, (lv, _name) in totes_at(list(client)).items()
	}


def _item_clients(items):
	return dict(
		frappe.get_all(
			"Item",
			{"name": ["in", list(items) or [""]]},
			["name", "wt_client"],
			as_list=True,
			limit_page_length=0,
		)
	)


def client_stock(customer, company, warehouse=None, flag="enable_client_stock", date=None):
	"""[{warehouse, level, item_code, uom, qty}] of one client, now or at the end of `date`."""
	areas = _areas(company, flag, warehouse)
	rows = [r for r in stock_on(areas, date or getdate())]
	of_item = _item_clients({r[1] for r in rows})
	return [
		frappe._dict(warehouse=wh, level=areas[wh][0], item_code=item, uom=uom, qty=flt(qty))
		for wh, item, uom, qty in rows
		if (areas[wh][1] or of_item.get(item)) == customer
	]


def stock_report(filters):
	"""The Client Stock report."""
	frappe.has_permission("Bin", "read", throw=True)
	company = filters.get("company")
	if not _areas(company, "enable_client_stock"):
		frappe.throw(_("Client stock is not enabled in WMS Settings."), frappe.PermissionError)
	readable = set(frappe.get_list("Warehouse", {"company": company}, pluck="name", limit_page_length=0))
	customers = [filters.customer] if filters.get("customer") else _clients(company)
	rows = []
	for customer in customers:
		for r in client_stock(customer, company):
			if r.level in readable:
				rows.append(
					{
						"customer": customer,
						**r,
						"item_name": frappe.get_cached_value("Item", r.item_code, "item_name"),
					}
				)
	return rows


def _clients(company):
	return sorted(
		set(frappe.get_all("Warehouse", {"company": company, "wt_client": ["is", "set"]}, pluck="wt_client"))
		| set(frappe.get_all("Item", {"wt_client": ["is", "set"]}, pluck="wt_client"))
	)


# ── billing ────────────────────────────────────────────────


def charges(rate, start, end):
	"""What a Client Rate charges from `start` to `end`, both days included: {storage, handled_in, handled_out}, counted
	in the unit of the rate. Goods moved inside the client's own area are not handling."""
	areas = _areas(rate.company, "enable_client_billing", rate.warehouse)
	if not areas:
		frappe.throw(_("Client billing is not enabled in WMS Settings here."), frappe.PermissionError)
	moves = frappe.db.sql(
		"""
		SELECT s.warehouse, s.item_code, s.posting_date AS day, s.qty_after_transaction AS qty, s.voucher_type,
			s.voucher_no, s.actual_qty AS moved
		FROM `tabStock Ledger Entry` s
		WHERE s.warehouse IN %(whs)s AND s.posting_date BETWEEN %(start)s AND %(end)s AND s.is_cancelled = 0
		ORDER BY s.posting_datetime, s.creation
	""",
		{"whs": tuple(areas), "start": start, "end": end},
		as_dict=True,
	)
	opening = stock_on(areas, add_days(start, -1))
	of_item = _item_clients({m.item_code for m in moves} | {o[1] for o in opening})

	def ours(wh, item):
		return (areas[wh][1] or of_item.get(item)) == rate.customer

	have = {(wh, item): flt(qty) for wh, item, _uom, qty in opening if ours(wh, item)}
	by_day, by_voucher = {}, {}
	for m in moves:
		if not ours(m.warehouse, m.item_code):
			continue
		by_day.setdefault(getdate(m.day), []).append(m)
		if m.voucher_type != "Stock Reconciliation":
			key = (m.voucher_no, m.item_code)
			by_voucher[key] = by_voucher.get(key, 0) + flt(m.moved)
	# ponytail: a tote counts on the level where it stands today; read its moves too if clients share totes
	storage, day = 0.0, getdate(start)
	while day <= getdate(end):
		for m in by_day.get(day, []):
			have[m.warehouse, m.item_code] = flt(m.qty)
		on = {k: q for k, q in have.items() if q > 0}
		if rate.storage_basis == "Level per Day":
			storage += len({areas[wh][0] for wh, _item in on})
		elif rate.storage_basis == "Kg per Day":
			storage += sum(q * _kg(item) for (_wh, item), q in on.items())
		else:
			storage += sum(on.values())
		day = getdate(add_days(day, 1))
	return {
		"storage": flt(storage, 3),
		"handled_in": flt(sum(q for q in by_voucher.values() if q > 0), 3),
		"handled_out": flt(-sum(q for q in by_voucher.values() if q < 0), 3),
	}


def _kg(item_code):
	i = frappe.get_cached_value(
		"Item", item_code, ["stock_uom", "weight_per_unit", "weight_uom"], as_dict=True
	)
	return kg_per_unit(i.stock_uom, i.weight_per_unit, i.weight_uom) or 0


@frappe.whitelist()
def get_charges(client_rate: str, start: str, end: str):
	rate = frappe.get_doc("Client Rate", client_rate)
	rate.check_permission("read")
	return charges(rate, *_period(start, end))


def _period(start, end):
	start, end = getdate(start), getdate(end)
	if end < start or date_diff(end, start) > 366:
		frappe.throw(_("Choose a period of at most one year."))
	if end >= getdate():
		frappe.throw(_("The period must be over: its last day has to be before today."))
	return start, end


@frappe.whitelist(methods=["POST"])
def make_invoice(client_rate: str, start: str, end: str):
	"""A draft Sales Invoice for the storage and handling of a period that was not billed yet."""
	start, end = _period(start, end)
	rate = frappe.get_doc("Client Rate", client_rate, for_update=True)  # two people must not bill it at once
	rate.check_permission("read")
	frappe.has_permission("Sales Invoice", "create", throw=True)
	if done := frappe.db.get_value(
		"Sales Invoice",
		{
			"wt_client_rate": rate.name,
			"docstatus": ["<", 2],
			"wt_billed_from": ["<=", end],
			"wt_billed_to": [">=", start],
		},
	):
		frappe.throw(_("{0} already bills some of these days.").format(done), title=_("Billed already"))
	got = charges(rate, start, end)
	days = f"{formatdate(start)} - {formatdate(end)}"
	lines = [
		(
			rate.storage_item,
			got["storage"],
			rate.storage_rate,
			_("Storage ({0}), {1}").format(_(rate.storage_basis), days),
		),
		(rate.handling_item, got["handled_in"], rate.handling_in_rate, _("Handling in, {0}").format(days)),
		(rate.handling_item, got["handled_out"], rate.handling_out_rate, _("Handling out, {0}").format(days)),
	]
	items = [
		{"item_code": item, "qty": qty, "rate": price, "description": text}
		for item, qty, price, text in lines
		if item and flt(qty) and flt(price)
	]
	if not items:
		frappe.throw(_("There is nothing to bill for these days."))
	invoice = frappe.get_doc(
		doctype="Sales Invoice",
		customer=rate.customer,
		company=rate.company,
		wt_client_rate=rate.name,
		wt_billed_from=start,
		wt_billed_to=end,
		items=items,
	)
	invoice.set_missing_values()
	for row, line in zip(invoice.items, items, strict=True):  # a price list must not change what was agreed
		row.update(
			{"rate": line["rate"], "price_list_rate": line["rate"], "description": line["description"]}
		)
	return invoice.insert().name


# ── the client's own page ──────────────────────────────────


def _hash(key):
	return hashlib.sha256((key or "").encode()).hexdigest()


@frappe.whitelist(methods=["POST"])
def new_link(customer: str, company: str, warehouse: str | None = None, days: int = 0):
	"""Make a private link. Its key is shown once and only its hash is kept."""
	settings = settings_for(warehouse)
	if not cint(settings.get("enable_client_window")):
		frappe.throw(_("The client window is not enabled in WMS Settings."), frappe.PermissionError)
	key = secrets.token_urlsafe(32)
	link = frappe.get_doc(
		doctype="Client Link",
		customer=customer,
		company=company,
		warehouse=warehouse,
		expires_on=add_to_date(now_datetime(), days=cint(days) or cint(settings.client_link_days) or 30),
		key_hash=_hash(key),
	).insert()
	# after the #, so that it is in no server log and is not passed on by the browser
	return {"name": link.name, "url": frappe.utils.get_url(f"/client-stock#{key}")}


# Clients have no login: the random key in their link is checked first, and only their own stock is returned.
# nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=60)
def get_client_window(key: str):
	"""What the page shows: the stock of the link's client, with the fields the settings allow."""
	link = frappe.db.get_value(
		"Client Link",
		{"key_hash": _hash(key), "disabled": 0, "expires_on": [">", now_datetime()]},
		["name", "customer", "company", "warehouse"],
		as_dict=True,
	)
	# the same answer for wrong, old, withdrawn and switched off
	if not link or not cint(settings_for(link.warehouse).get("enable_client_window")):
		frappe.throw(
			_("This link is not valid any more. Ask your warehouse for a new one."), frappe.PermissionError
		)
	settings = settings_for(link.warehouse)
	rows = client_stock(link.customer, link.company, link.warehouse, flag="enable_client_window")
	where = _locate(list({r.level for r in rows})) if settings.client_sees_locations else {}
	out = {}
	for r in rows:
		item = out.setdefault(
			r.item_code,
			{
				"item_code": r.item_code,
				"item_name": frappe.get_cached_value("Item", r.item_code, "item_name"),
				"uom": r.uom,
				"qty": 0,
			},
		)
		item["qty"] += r.qty
		if settings.client_sees_locations:
			place = where.get(r.level) or {}
			label = " / ".join(t for t in (place.get("floor_name"), place.get("slot_label"), r.level) if t)
			item.setdefault("places", []).append({"place": label, "qty": r.qty})
	if settings.client_sees_batches:
		_add_expiry(out, rows)
	frappe.db.set_value("Client Link", link.name, "last_opened", now_datetime(), update_modified=False)
	return {
		"customer": frappe.db.get_value("Customer", link.customer, "customer_name"),
		"company": link.company,
		"at": frappe.utils.format_datetime(now_datetime()),
		"rows": sorted(out.values(), key=lambda r: r["item_name"] or r["item_code"]),
	}


def _add_expiry(out, rows):
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	for r in rows:
		if not frappe.get_cached_value("Item", r.item_code, "has_batch_no"):
			continue
		for b in get_batch_qty(item_code=r.item_code, warehouse=r.warehouse, for_stock_levels=True) or []:
			if flt(b.qty) > 0:
				mine = out[r.item_code].setdefault("batches", {})
				row = mine.setdefault(
					b.batch_no,
					{
						"batch": b.batch_no,
						"qty": 0,
						"expiry": frappe.db.get_value("Batch", b.batch_no, "expiry_date"),
					},
				)
				row["qty"] += flt(b.qty)
	for item in out.values():
		item["batches"] = sorted(item.get("batches", {}).values(), key=lambda b: str(b["expiry"] or "9999"))
