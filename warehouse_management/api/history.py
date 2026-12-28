"""Where did it go? The whole story of an item, serial no or batch: received, moved, picked, counted, shipped.

Read-only, and nothing is stored: it joins the stock ledger, tote moves, Pick Lists and Cycle Counts that already
exist. Off until Enable Item History is ticked; a warehouse whose WMS Settings have it off is left out."""

from bisect import bisect_right

import frappe
from frappe import _
from frappe.utils import cint, flt, format_datetime, get_fullname

from warehouse_management.api.insights import VALUE_ROLES
from warehouse_management.api.scan import resolve
from warehouse_management.api.warehouse_3d import _locate, _permitted_warehouses, settings_for_name
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_names

MAX_EVENTS = 1000
PARTY = {
	"Delivery Note": "customer_name",
	"Sales Invoice": "customer_name",
	"Purchase Receipt": "supplier_name",
	"Purchase Invoice": "supplier_name",
}
PRODUCTION = ("Manufacture", "Repack", "Material Consumption for Manufacture")


@frappe.whitelist()
def get_history(code: str, limit: int = 50):
	"""The latest `limit` events of what was scanned, newest first, and where it is now."""
	scanned = resolve(code)  # checks the permissions on it
	if not frappe.db.exists("WMS Settings", {"enable_item_history": 1}):
		frappe.throw(_("Item History is not enabled in WMS Settings."), frappe.PermissionError)
	if scanned["kind"] not in ("item", "serial", "batch"):
		frappe.throw(_("Scan an item, serial no or batch to see its history."))
	limit = min(max(cint(limit), 1), MAX_EVENTS)
	args = {
		"kind": scanned["kind"],
		"item": scanned["item_code"],
		"ref": scanned.get("serial_no") or scanned.get("batch_no"),
		"rows": 2 * limit + 1,  # a move is two ledger rows
	}

	ledger, cut = _ledger(scanned["kind"], args)
	totes = _totes(scanned["kind"], args)
	events = _stock_events(ledger, scanned["kind"]) + _tote_events(totes)
	for part, part_cut in (_picks(scanned["kind"], args), _counts(scanned["kind"], args)):
		events += part
		cut = max((c for c in (cut, part_cut) if c), default=None)
	if cut:  # some source has more: below this time the story would have holes
		events = [e for e in events if e["at"] > cut]
	events.sort(key=lambda e: (e["at"], e["order"]), reverse=True)
	more = bool(cut) or len(events) > limit
	now = _now(scanned)

	seen = {w for e in events for w in (e["from"], e["to"]) if w} | {n["warehouse"] for n in now}
	permitted = _permitted_warehouses()
	visible = _visible(seen & permitted)
	events = [e for e in events if e["from"] in visible or e["to"] in visible][:limit]
	if more and len(events) < limit < MAX_EVENTS:
		return get_history(
			code, limit * 2
		)  # many rows share one time, or are in warehouses this user cannot see
	_name_documents(events)
	_name_people(events, visible)
	place = _places(seen, totes, permitted)
	for e in events:
		for side in ("from", "to"):
			e[side] = place(e[side], e["at"]) if e[side] in visible else {"hidden": True} if e[side] else None
		del e["order"]
	return {
		**scanned,
		"now": [{**n, **place(n["warehouse"])} for n in now if n["warehouse"] in visible],
		"in_stock": flt(sum(flt(n["qty"]) for n in now if n["warehouse"] in permitted), 6),
		"events": events,
		"more": more,
		"limit": limit,
		"last_page": limit >= MAX_EVENTS,
	}


@frappe.whitelist()
def get_story(warehouse: str, code: str | None = None, limit: int = 50):
	"""The same story as a list beside the map."""
	code = (code or "").strip()
	if not code:
		return {"rows": [], "none": _("Type an item, serial no or batch.")}
	h = get_history(code, limit)

	def place(p):
		if p.get("hidden"):
			return _("a place you cannot see")
		return " \u203a ".join(x for x in [*p["path"], p["label"], p["tote"]] if x)

	def amount(qty):
		return "" if h["kind"] == "serial" or not qty else f"{flt(qty):g} {h.get('uom') or ''}".strip()

	rows = []
	for e in h["events"]:
		at = e["to"] if e["to"] and not e["to"].get("hidden") else e["from"] or {}
		about = [format_datetime(e["at"]), e.get("who"), e.get("party"), e.get("name")]
		rows.append(
			{
				"title": " ".join(x for x in [e["what"], amount(e["qty"])] if x),
				"text": " → ".join(place(p) for p in (e["from"], e["to"]) if p)
				+ ". "
				+ " · ".join(str(x) for x in about if x),
				"warehouse": at.get("warehouse") if at.get("floor") else None,
				"floor": at.get("floor"),
				"slot": at.get("slot"),
				"link": frappe.utils.get_url_to_form(e["doctype"], e["name"]) if e.get("name") else None,
			}
		)
	if h["more"]:
		rows.append(
			{"title": _("Older records are in ERPNext's Stock Ledger report.")}
			if h["last_page"]
			else {"title": _("There is more"), "args": {"code": code, "limit": h["limit"] * 2}}
		)
	now = _("Not in stock now")
	if h["in_stock"]:
		now = _("Now in stock") + f": {amount(h['in_stock'])}".rstrip(": ")
	title = h["item_code"] if h["kind"] == "item" else f"{h['code']} · {h['item_code']}"
	return {
		"note": f"{h.get('item_name') or ''} ({title}). {now}",
		"rows": rows,
		"none": _("No records yet."),
	}


def _event(at, what, frm=None, to=None, qty=None, order=None, **more):
	return {"at": at, "order": order or at, "what": what, "from": frm, "to": to, "qty": qty, **more}


def _cut(rows, args):
	"""When a source has more rows than were read, the time from which it is complete."""
	return rows[-1].at if len(rows) >= args["rows"] else None


# ── the stock ledger ───────────────────────────────────────


def _ledger_sql(kind, where=""):
	columns = """s.posting_datetime AS at, s.creation, s.warehouse, s.qty_after_transaction AS balance, s.voucher_type,
		s.voucher_no, s.voucher_detail_no, s.owner"""
	if kind == "item":
		return f"""SELECT {columns}, s.actual_qty AS qty FROM `tabStock Ledger Entry` s
			WHERE s.item_code = %(item)s AND s.is_cancelled = 0 {where}"""
	# entries from before ERPNext 15 have no bundle: the numbers are on the ledger row itself
	old = {
		"serial": "LOCATE(CONCAT('\n', %(ref)s, '\n'), CONCAT('\n', s.serial_no, '\n')) > 0",
		"batch": "s.batch_no = %(ref)s",
	}[kind]
	old_qty = "SIGN(s.actual_qty)" if kind == "serial" else "s.actual_qty"
	return f"""SELECT {columns}, SIGN(s.actual_qty) * SUM(ABS(e.qty)) AS qty
		FROM `tabSerial and Batch Entry` e
		JOIN `tabStock Ledger Entry` s ON s.serial_and_batch_bundle = e.parent
		WHERE e.{kind}_no = %(ref)s AND s.item_code = %(item)s AND s.is_cancelled = 0 {where}
		GROUP BY s.name
		UNION ALL SELECT {columns}, {old_qty} AS qty FROM `tabStock Ledger Entry` s
		WHERE s.item_code = %(item)s AND s.is_cancelled = 0 AND IFNULL(s.serial_and_batch_bundle, '') = ''
			AND {old} {where}"""


def _ledger(kind, args):
	rows = frappe.db.sql(
		_ledger_sql(kind) + " ORDER BY at DESC, creation DESC LIMIT %(rows)s", args, as_dict=True
	)
	return rows, _cut(rows, args)


def _stock_events(rows, kind):
	"""One event per document line: the two ledger rows of a transfer are one move."""
	lines = {}
	for r in rows:
		lines.setdefault((r.voucher_type, r.voucher_no, r.voucher_detail_no), []).append(r)
	entries = list({no for voucher_type, no, _line in lines if voucher_type == "Stock Entry"})
	purpose = dict(
		frappe.get_all("Stock Entry", {"name": ["in", entries or [""]]}, ["name", "purpose"], as_list=True)
	)
	out = []
	for (voucher_type, voucher_no, _line), parts in lines.items():
		net = {}
		for r in parts:
			net[r.warehouse] = flt(net.get(r.warehouse, 0) + flt(r.qty), 6)
		frm = next((w for w, qty in net.items() if qty < 0), None)
		to = next((w for w, qty in net.items() if qty > 0), None)
		qty = net[to] if to else -net[frm] if frm else None
		r = parts[0]
		if voucher_type == "Stock Reconciliation":
			what = _("Added by a stock correction") if to else _("Taken off by a stock correction")
			if not frm and not to:
				# a plain item's correction carries the new balance only; a serial no or batch was confirmed
				what = (
					_("Stock set to {0}").format(f"{flt(r.balance):g}") if kind == "item" else _("Confirmed")
				)
				to = r.warehouse
		elif frm and to:
			what = _("Moved")
		elif voucher_type == "Stock Entry":
			made = purpose.get(voucher_no) in PRODUCTION
			what = (_("Made") if made else _("Received")) if to else _("Used") if made else _("Issued")
		elif voucher_type in ("Delivery Note", "Sales Invoice"):
			what = _("Returned by the customer") if to else _("Shipped")
		elif voucher_type in ("Purchase Receipt", "Purchase Invoice"):
			what = _("Received") if to else _("Returned to the supplier")
		else:
			what = _("Came in") if to else _("Went out")
		out.append(
			_event(r.at, what, frm, to, qty, r.creation, who=r.owner, doctype=voucher_type, name=voucher_no)
		)
	return out


# ── totes ──────────────────────────────────────────────────


def _totes(kind, args):
	"""{tote warehouse: its id, its moves, and what it held of this over time} for every tote this was ever in."""
	# ponytail: all rows of this in totes, and all moves of those totes; add a period if a tote gathers thousands
	held = {}
	for r in frappe.db.sql(
		_ledger_sql(kind, "AND s.warehouse IN (SELECT warehouse FROM `tabStorage Bin`)")
		+ " ORDER BY at, creation",
		args,
		as_dict=True,
	):
		times, qtys = held.setdefault(r.warehouse, ([], []))
		times.append(r.at)
		qtys.append(flt(r.balance) if kind == "item" else flt((qtys[-1] if qtys else 0) + flt(r.qty), 6))
	totes = {
		t.warehouse: frappe._dict(name=t.name, location=t.location, held=held[t.warehouse], moves=[])
		for t in frappe.get_all(
			"Storage Bin", {"warehouse": ["in", list(held) or [""]]}, ["name", "warehouse", "location"]
		)
	}
	by_name = {t.name: t for t in totes.values()}
	for m in frappe.get_all(
		"Storage Bin Movement",
		{"storage_bin": ["in", list(by_name) or [""]]},
		["storage_bin", "creation", "from_location", "to_location", "owner"],
		order_by="creation",
	):
		by_name[m.storage_bin].moves.append(m)
	return totes


def _tote_events(totes):
	"""The moves a tote made while this was in it."""
	out = []
	for t in totes.values():
		times, qtys = t.held
		for m in t.moves:
			i = bisect_right(times, m.creation) - 1
			if i >= 0 and qtys[i] > 0 and m.from_location:
				out.append(
					_event(
						m.creation,
						_("Moved with tote {0}").format(t.name),
						m.from_location,
						m.to_location,
						qtys[i],
						who=m.owner,
					)
				)
	return out


# ── picks and counts ───────────────────────────────────────


def _picks(kind, args):
	rows = frappe.db.sql(
		"""SELECT p.name, p.creation AS at, r.warehouse, SUM(r.picked_qty) AS qty
		FROM `tabPick List Item` r JOIN `tabPick List` p ON p.name = r.parent
		WHERE r.item_code = %(item)s AND r.picked_qty > 0 AND p.docstatus = 1
			AND (%(kind)s != 'batch' OR r.batch_no = %(ref)s)
			AND (%(kind)s != 'serial'
				OR LOCATE(CONCAT('\n', %(ref)s, '\n'), CONCAT('\n', r.serial_no, '\n')) > 0)
		GROUP BY p.name, r.warehouse ORDER BY p.creation DESC LIMIT %(rows)s""",
		args,
		as_dict=True,
	)
	# a Pick List does not say when it was picked, and shipping changes its dates: its change log has the submit
	done = {}
	for v in frappe.get_all(
		"Version",
		{
			"ref_doctype": "Pick List",
			"docname": ["in", list({r.name for r in rows}) or [""]],
			"data": ["like", '%"docstatus"%'],
		},
		["docname", "creation", "owner"],
		order_by="creation",
	):
		done.setdefault(v.docname, v)
	events = []
	for r in rows:
		submitted = done.get(r.name) or frappe._dict(creation=r.at)
		events.append(
			_event(
				submitted.creation,
				_("Picked"),
				r.warehouse,
				qty=1 if kind == "serial" else r.qty,
				who=submitted.owner,
				doctype="Pick List",
				name=r.name,
			)
		)
	return events, _cut(rows, args)


def _counts(kind, args):
	"""Approved counts only: a count that waits for approval is not a fact yet."""
	rows = frappe.db.sql(
		"""SELECT c.name, c.counted_at AS at, c.counted_by, r.warehouse, SUM(r.counted_qty) AS qty
		FROM `tabCycle Count Item` r JOIN `tabCycle Count` c ON c.name = r.parent
		WHERE r.item_code = %(item)s AND r.counted = 1 AND c.docstatus = 1 AND c.counted_at IS NOT NULL
			AND (%(kind)s != 'batch' OR r.batch_no = %(ref)s)
			AND (%(kind)s != 'serial'
				OR LOCATE(CONCAT('\n', %(ref)s, '\n'), CONCAT('\n', r.counted_serials, '\n')) > 0)
		GROUP BY c.name, r.warehouse ORDER BY c.counted_at DESC LIMIT %(rows)s""",
		args,
		as_dict=True,
	)
	return [
		_event(
			r.at,
			_("Counted"),
			to=r.warehouse,
			qty=1 if kind == "serial" else r.qty,
			who=r.counted_by,
			doctype="Cycle Count",
			name=r.name,
		)
		for r in rows
	], _cut(rows, args)


# ── names ──────────────────────────────────────────────────


def _now(scanned):
	if scanned["kind"] == "serial":
		return [{"warehouse": scanned["warehouse"], "qty": 1}] if scanned["warehouse"] else []
	if scanned["kind"] == "batch":
		from erpnext.stock.doctype.batch.batch import get_batch_qty

		rows = get_batch_qty(batch_no=scanned["batch_no"], item_code=scanned["item_code"]) or []
		return [
			{"warehouse": r.get("warehouse"), "qty": flt(r.get("qty"))} for r in rows if flt(r.get("qty")) > 0
		]
	return frappe.get_all(
		"Bin",
		{"item_code": scanned["item_code"], "actual_qty": [">", 0]},
		["warehouse", "actual_qty as qty"],
		order_by="actual_qty desc",
	)


def _places(warehouses, totes, permitted):
	"""place(warehouse, when) -> what to call it; a tote is where it stood at that time."""
	levels = {w for w in warehouses if w not in totes} | {
		w for t in totes.values() for m in t.moves for w in (m.from_location, m.to_location) if w
	}
	levels |= {t.location for t in totes.values() if t.location}
	levels &= permitted  # a tote may have stood where this user may not look
	where = _locate(list(levels))
	names = dict(
		frappe.get_all(
			"Warehouse", {"name": ["in", list(levels) or [""]]}, ["name", "warehouse_name"], as_list=True
		)
	)

	def place(warehouse, when=None):
		tote = totes.get(warehouse)
		level = warehouse
		if tote:
			level = tote.location
			if when and tote.moves:
				i = bisect_right([m.creation for m in tote.moves], when) - 1
				level = tote.moves[i].to_location if i >= 0 else tote.moves[0].from_location
		loc = where.get(level) or {}
		path = [loc.get("floor_name"), *(loc.get("zone_path") or []), loc.get("slot_label")]
		return {
			"tote": tote and tote.name,
			"label": names.get(level),
			"path": [p for p in path if p],
			"warehouse": level,
			"floor": loc.get("floor"),
			"slot": loc.get("slot"),
		}

	return place


def _name_documents(events):
	"""Who it went to or came from, and a link, for the documents the user may read."""
	readable = {}
	for doctype in {e["doctype"] for e in events if e.get("doctype")}:
		if not frappe.has_permission(doctype, "read"):
			continue
		names = list({e["name"] for e in events if e.get("doctype") == doctype})
		for d in frappe.get_list(
			doctype,
			{"name": ["in", names]},
			["name", PARTY[doctype]] if PARTY.get(doctype) else ["name"],
			limit_page_length=0,
		):
			readable[doctype, d.name] = d
	for e in events:
		doc = readable.get((e.get("doctype"), e.get("name")))
		if doc:
			e["party"] = doc.get(PARTY.get(e["doctype"]))
		else:
			e["doctype"] = e["name"] = None


def _visible(warehouses):
	"""{warehouse: the WMS Settings it goes by} where Item History is on. The warehouse that a shop's tills sell from
	belongs to the shop, so the shop's settings count for it too."""
	names = settings_names(warehouses)
	shops = frappe.get_all(
		"Warehouse", {"wt_sells_from": ["in", list(names) or [""]]}, ["name", "wt_sells_from as till"]
	)
	of_shop = settings_names([s.name for s in shops])
	on = [(w, n) for w, n in names.items()] + [(s.till, of_shop.get(s.name)) for s in shops]
	return {w: n for w, n in reversed(on) if n and cint(settings_for_name(n).get("enable_item_history"))}


def _name_people(events, visible):
	"""Who did it, for the roles that the warehouse's own WMS Settings allow to see that."""
	mine = set(frappe.get_roles())
	allowed = {}
	for name in set(visible.values()):
		roles = {r.role for r in settings_for_name(name).get("history_roles") or []} or VALUE_ROLES
		allowed[name] = bool(roles & mine)
	for e in events:
		sides = [w for w in (e["from"], e["to"]) if w in visible]
		show = e.get("who") and all(allowed[visible[w]] for w in sides)
		e["who"] = get_fullname(e["who"]) if show else None
