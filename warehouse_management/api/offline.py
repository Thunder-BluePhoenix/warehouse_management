"""WMS Scan without a network: what the phone has to know beforehand, and the work it sends once it is back.

The phone keeps put-aways, tote moves and counts with an id of its own. The id is recorded with the work, so that sending
something twice, because an answer got lost, does it only once. Every rule runs here, when it arrives."""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime, strip_html

from warehouse_management.api import scan
from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.warehouse_3d import _permitted_warehouses, _require_view_permission
from warehouse_management.warehouse_rules import location_of

TASKS = {"putaway": scan.putaway, "move_tote": scan.move_tote, "record_count": scan.record_count}
MOST = 20000  # codes of one kind that fit on a phone


def _on(levels):
	return set(_where_enabled(list(levels), lambda s: cint(s.get("enable_offline_scan"))))


@frappe.whitelist()
def get_pack():
	"""The codes a phone can recognise by itself: levels, totes, items, barcodes, batches and serial nos in stock."""
	_require_view_permission()
	allowed = _permitted_warehouses()
	levels = {
		w.name: w.warehouse_name
		for w in frappe.get_all(
			"Warehouse", {"wt_warehouse_type": "Level", "disabled": 0}, ["name", "warehouse_name"]
		)
		if w.name in allowed
	}
	on = _on(levels)
	if not on:
		frappe.throw(_("Offline scanning is not enabled in WMS Settings."), frappe.PermissionError)
	items = frappe.get_list(
		"Item",
		filters={"disabled": 0, "is_stock_item": 1},
		fields=["name", "item_name", "stock_uom", "has_serial_no", "has_batch_no"],
		limit_page_length=MOST,
	)
	known = {i.name for i in items}

	def of_items(rows):
		return {code: item for code, item in rows if item in known}

	return {
		"at": str(now_datetime()),
		"levels": {n: label for n, label in levels.items() if n in on},
		"totes": {
			t.name: [t.warehouse, t.location]
			for t in frappe.get_list(
				"Storage Bin",
				filters={"disabled": 0, "location": ["in", list(on)]},
				fields=["name", "warehouse", "location"],
				limit_page_length=MOST,
			)
		},
		"items": {i.name: [i.item_name, i.stock_uom, i.has_serial_no, i.has_batch_no] for i in items},
		"barcodes": of_items(
			frappe.get_all("Item Barcode", fields=["barcode", "parent"], as_list=True, limit_page_length=MOST)
		),
		"batches": of_items(
			frappe.get_list(
				"Batch",
				filters={"disabled": 0},
				fields=["name", "item"],
				as_list=True,
				limit_page_length=MOST,
			)
			if frappe.has_permission("Batch")
			else []
		),
		"serials": of_items(
			frappe.get_list(
				"Serial No",
				filters={"warehouse": ["is", "set"]},
				fields=["name", "item_code"],
				as_list=True,
				limit_page_length=MOST,
			)
			if frappe.has_permission("Serial No")
			else []
		),
	}


@frappe.whitelist(methods=["POST"])
def sync(jobs: str | list):
	"""Do what a phone did offline, in its order: [{id, task, args, at}]. Returns {id: {done, error}}."""
	_require_view_permission()
	out = {}
	for job in frappe.parse_json(jobs)[:50]:
		key = str(job.get("id") or "")
		if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", key) or job.get("task") not in TASKS:
			frappe.throw(_("This is not a scan of WMS Scan."))
		out[key] = _do(key, job)
	return out


def _do(key, job):
	before = frappe.db.get_value("Offline Scan", key, ["status", "user"], as_dict=True)
	if before:  # one try at a time
		before = frappe.db.get_value("Offline Scan", key, ["status", "user"], as_dict=True, for_update=True)
	if before and before.user != frappe.session.user:
		frappe.throw(_("This scan belongs to somebody else."), frappe.PermissionError)
	if before and before.status == "Done":
		return {"done": True}
	args = job.get("args") or {}
	record = {
		"task": job["task"],
		"user": frappe.session.user,
		"scanned_at": get_datetime(job.get("at") or now_datetime()),
		"details": json.dumps(args, indent=1),
	}
	frappe.db.savepoint("offline_scan")
	try:
		# written first: the same scan arriving twice at once waits here, and then fails on the name
		_record(key, {**record, "status": "Done", "error": None}, before)
		_check_places(job["task"], args)
		result = TASKS[job["task"]](**args)
		frappe.db.set_value("Offline Scan", key, "result", json.dumps(result, default=str))
		return {"done": True}
	except Exception as e:
		frappe.db.rollback(save_point="offline_scan")
		frappe.clear_messages()
		if not before and frappe.db.get_value("Offline Scan", key, "status", for_update=True) == "Done":
			return {"done": True}
		if not isinstance(e, frappe.ValidationError | frappe.PermissionError | TypeError):
			frappe.log_error("Offline scan failed", reference_doctype="Offline Scan", reference_name=key)
		error = strip_html(str(e)) or _("It could not be done.")
		_record(key, {**record, "status": "Failed", "error": error}, before)
		return {"done": False, "error": error}


def _record(key, values, exists):
	if exists:
		frappe.db.set_value("Offline Scan", key, values)
	else:
		frappe.get_doc(doctype="Offline Scan", scan_id=key, **values).insert(ignore_permissions=True)


def _check_places(task, args):
	if task == "putaway":
		targets = [line.get("target") for line in args.get("lines") or []]
	else:
		targets = [args.get("location") or args.get("warehouse")]
	levels = set()
	for t in targets:
		tote = frappe.db.get_value("Storage Bin", t, "location")
		levels.add(tote or (location_of(t) if frappe.db.exists("Warehouse", t) else t))
	if levels - _on([lv for lv in levels if lv]):
		frappe.throw(_("Offline scanning is not enabled in WMS Settings here."), frappe.PermissionError)
