"""How the warehouse looked on a past day, read back from the stock ledger and the tote moves."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_datetime, nowdate

from warehouse_management.api.insights import AMBER, GREEN, RED
from warehouse_management.api.space import _levels, located
from warehouse_management.api.warehouse_3d import _capacities
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def stock_on(warehouses, date):
	"""[(warehouse, item_code, uom, qty)] at the end of `date`: the balance each last ledger entry left."""
	return frappe.db.sql(
		"""
		SELECT s.warehouse, s.item_code, i.stock_uom, s.qty_after_transaction FROM (
			SELECT warehouse, item_code, qty_after_transaction,
				ROW_NUMBER() OVER (PARTITION BY warehouse, item_code ORDER BY posting_datetime DESC, creation DESC) AS n
			FROM `tabStock Ledger Entry`
			WHERE warehouse IN %(whs)s AND posting_date <= %(date)s AND is_cancelled = 0
		) s JOIN `tabItem` i ON i.name = s.item_code WHERE s.n = 1 AND s.qty_after_transaction > 0
	""",
		{"whs": tuple(warehouses) or ("",), "date": date},
	)


def _totes_on(company, date):
	"""{tote warehouse: where it stood at the end of `date`}. A later move tells where it came from."""
	totes = {
		t.name: t
		for t in frappe.get_all("Storage Bin", {"company": company}, ["name", "warehouse", "location"])
	}
	at = {t.warehouse: t.location for t in totes.values()}
	for m in frappe.get_all(
		"Storage Bin Movement",
		{"creation": [">=", get_datetime(add_days(date, 1))], "storage_bin": ["in", list(totes) or [""]]},
		["storage_bin", "from_location"],
		order_by="creation desc",  # the earliest one after that day is read last and stays
	):
		at[totes[m.storage_bin].warehouse] = m.from_location
	return at


@frappe.whitelist()
def get_day(warehouse: str, days_back: int = 0):
	levels, settings = _levels(warehouse, "enable_replay"), settings_for(warehouse)
	back = min(max(cint(days_back), 0), cint(settings.replay_days) or 90)
	date = add_days(nowdate(), -back)
	company = frappe.db.get_value("Warehouse", warehouse, "company")
	level_of = {lv: lv for lv in levels} | {
		w: lv for w, lv in _totes_on(company, date).items() if lv in levels
	}
	caps, on = _capacities(list(levels) or [""]), {}
	for wh, item, uom, qty in stock_on(level_of, date):
		mine = on.setdefault(level_of[wh], {"items": {}, "uoms": {}})
		mine["items"][item] = mine["items"].get(item, 0) + flt(qty)
		mine["uoms"][uom] = mine["uoms"].get(uom, 0) + flt(qty)
	colors, rows = {}, []
	for lv in levels:
		if lv not in on:
			continue
		full = [q / caps[lv][u] for u, q in on[lv]["uoms"].items() if caps.get(lv, {}).get(u)]
		most = sorted(on[lv]["items"].items(), key=lambda i: -i[1])
		text = ", ".join(f"{q:g} x {i}" for i, q in most[:3])
		if len(most) > 3:
			text += " " + _("and {0} more").format(len(most) - 3)
		colors[lv] = [3 if not full else 2 if max(full) >= 0.9 else 1 if max(full) >= 0.7 else 0, text]
		rows.append({"title": lv, "text": text, "warehouse": lv})
	return {
		"note": _("{0}: {1} of {2} levels in use").format(formatdate(date), len(on), len(levels)),
		"rows": located(rows[:200]),
		"none": _("Nothing was in stock here on that day."),
		"legend": [
			{"color": GREEN, "label": _("Below 70%")},
			{"color": AMBER, "label": _("70 to 90%")},
			{"color": RED, "label": _("Above 90%")},
			{"color": "#3b82f6", "label": _("Stock, no capacity set")},
		],
		"levels": colors,
	}
