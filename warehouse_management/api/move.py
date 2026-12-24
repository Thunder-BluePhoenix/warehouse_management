"""Move items on the map: drag an item from one storage level to another and it is posted as a Material Transfer.
A tote is dragged whole: it is recorded as a Storage Bin Movement, as when it is scanned, and its stock stays in it.

Off until Enable Moving Items on the Map is ticked in the WMS Settings both levels follow. Only stock that is free may
go: what is promised to an order, an open Pick List or a Stock Hold stays where the picker was told to find it."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api import scan
from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.refill import _open_picks, _stock
from warehouse_management.api.scan import post_transfer
from warehouse_management.api.warehouse_3d import _require_view_permission


def can_move():
	return bool(
		frappe.has_permission("Stock Entry", "create") and frappe.has_permission("Stock Entry", "submit")
	)


def _source(item_code, level, tote):
	"""The stock row to take from: the item on the level itself, or in a tote that stands there."""
	row = next(
		(b for b in _stock({item_code}) if b.level == level and (b.tote or None) == (tote or None)), None
	)
	if not row:
		frappe.throw(_("{0} is no longer on {1}. Refresh the map.").format(item_code, tote or level))
	return row


def _batches(item_code, warehouse):
	"""{batch: free qty} at `warehouse`, expired ones too: they have to be moved out of the way as well."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	planned = {
		batch: p for (_item, wh, batch), (_taken, p) in _open_picks({item_code}).items() if wh == warehouse
	}
	rows = get_batch_qty(item_code=item_code, warehouse=warehouse, for_stock_levels=True) or []
	return {r.batch_no: flt(r.qty) - planned.get(r.batch_no, 0) for r in rows if flt(r.qty) > 0}


def _check(levels):
	_require_view_permission()
	if set(levels) - set(_where_enabled(levels, lambda s: cint(s.get("enable_map_moves")))):
		frappe.throw(_("Moving items on the map is not enabled in WMS Settings."), frappe.PermissionError)
	for level in levels:
		frappe.has_permission("Warehouse", "read", level, throw=True)


@frappe.whitelist()
def get_movable(item_code: str, level: str, tote: str | None = None):
	"""What the Move dialog needs: how much is there, how much is free, and the batches or serial nos to choose from."""
	_check([level])
	row = _source(item_code, level, tote)
	item = frappe.get_cached_value(
		"Item", item_code, ["item_name", "stock_uom", "has_serial_no", "has_batch_no"], as_dict=True
	)
	out = {**item, "have": flt(row.actual_qty), "free": max(flt(row.free), 0), "batches": [], "serials": []}
	if item.has_serial_no:
		# ponytail: the first 500; more than that in one place is moved from WMS Scan by scanning them
		out["serials"] = frappe.get_all(
			"Serial No",
			{"item_code": item_code, "warehouse": row.warehouse},
			pluck="name",
			order_by="name",
			limit=500,
		)
	elif item.has_batch_no:
		free = _batches(item_code, row.warehouse)
		expiry = dict(
			frappe.get_all(
				"Batch", {"name": ["in", list(free) or [""]]}, ["name", "expiry_date"], as_list=True
			)
		)
		out["batches"] = sorted(
			(
				{"name": b, "free": min(max(q, 0), out["free"]), "expiry": expiry.get(b)}
				for b, q in free.items()
			),
			key=lambda b: (str(b["expiry"] or "9999"), b["name"]),
		)
	return out


@frappe.whitelist(methods=["POST"])
def move_item(
	item_code: str,
	level: str,
	target: str,
	qty: float = 0,
	tote: str | None = None,
	serial_no: str | None = None,
	batch_no: str | None = None,
):
	"""Post one Material Transfer of `qty` (or the serial nos, one per line) from `level`, or the tote on it, to the
	level `target`. The user's own permissions and the target's bay-type and weight rules apply."""
	_check(list({level, target}))
	row = _source(item_code, level, tote)
	if row.warehouse == target:
		frappe.throw(_("{0} is already on {1}.").format(item_code, target))
	item = frappe.get_cached_value(
		"Item", item_code, ["stock_uom", "has_serial_no", "has_batch_no"], as_dict=True
	)
	serials = sorted({s.strip() for s in (serial_no or "").splitlines() if s.strip()})
	if item.has_serial_no and not serials:
		frappe.throw(_("Choose which serial nos of {0} to move.").format(item_code))
	if item.has_batch_no and not batch_no and not serials:
		frappe.throw(_("Choose which batch of {0} to move.").format(item_code))
	qty = len(serials) if serials else flt(qty)
	if qty <= 0:
		frappe.throw(_("Qty must be greater than 0."))

	# read with a lock: somebody else may have taken from here since this request started
	now = frappe.db.get_value(
		"Bin", {"item_code": item_code, "warehouse": row.warehouse}, "actual_qty", for_update=True
	)
	if flt(now) != flt(row.actual_qty):
		frappe.throw(_("The stock on {0} has just changed. Try again.").format(tote or level))
	free = flt(row.free)
	if batch_no and not serials:
		free = min(free, _batches(item_code, row.warehouse).get(batch_no, 0))
	if qty > free:
		frappe.throw(
			_("Only {0} {1} can be moved; the rest is promised to orders, picks or holds.").format(
				f"{max(free, 0):g}", item.stock_uom
			),
			title=_("Not enough free stock"),
		)
	line = {
		"item_code": item_code,
		"qty": qty,
		"target": target,
		"serial_no": "\n".join(serials),
		"batch_no": batch_no,
	}
	return {
		"stock_entry": post_transfer(row.warehouse, [line], _("Moved on the warehouse map"), may_wait=True),
		"qty": qty,
	}


@frappe.whitelist(methods=["POST"])
def move_tote(tote: str, level: str, target: str):
	"""Move the tote that stands on `level`, with everything in it, to the level `target`."""
	_check(list({level, target}))
	# read with a lock: somebody else may have moved it since the map was drawn
	if frappe.db.get_value("Storage Bin", tote, "location", for_update=True) != level:
		frappe.throw(_("Tote {0} is no longer on {1}. Refresh the map.").format(tote, level))
	return scan.move_tote(tote, target)
