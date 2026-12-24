"""One list of the work to do now: picks, refills, put-aways and counts, each done by one person at a time.

The work itself is read from what is already there (open Pick Lists, Refill Rules, stock in the Goods In warehouse, Cycle
Counts). A Warehouse Task only records who took it, and until when."""

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, now_datetime

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.warehouse_3d import _floor_bounds, _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

KINDS = ("Pick", "Refill", "Put Away", "Count")


def _on(warehouses):
	return set(_where_enabled(list(warehouses), lambda s: cint(s.get("enable_task_queue"))))


def _inside(warehouse):
	"""The names under `warehouse`, or None for everywhere."""
	if not warehouse:
		return None
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	b = _floor_bounds(warehouse)
	names = set(frappe.get_all("Warehouse", {"lft": [">=", b.lft], "rgt": ["<=", b.rgt]}, pluck="name"))
	return names | set(frappe.get_all("Storage Bin", {"location": ["in", list(names)]}, pluck="warehouse"))


def _picks():
	names = frappe.get_list("Pick List", {"docstatus": 0}, pluck="name", limit_page_length=0)
	rows = frappe.db.sql(
		"""SELECT p.name, MIN(i.warehouse) AS warehouse, COUNT(*) AS n, p.creation
		FROM `tabPick List` p JOIN `tabPick List Item` i ON i.parent = p.name
		WHERE p.name IN %(names)s AND i.picked_qty < i.stock_qty AND IFNULL(i.warehouse, '') != ''
		GROUP BY p.name ORDER BY p.creation""",
		{"names": tuple(names) or ("",)},
		as_dict=True,
	)
	return [
		{"key": r.name, "warehouse": r.warehouse, "title": r.name, "text": _("{0} lines to pick").format(r.n)}
		for r in rows
	]


def _refills(warehouse):
	from warehouse_management.api.refill import get_refills

	if not frappe.db.exists("WMS Settings", {"enable_replenishment": 1}) or not frappe.has_permission(
		"Refill Rule"
	):
		return []
	out = {}
	for m in get_refills(warehouse)["moves"]:
		row = out.setdefault(
			f"{m['item_code']}|{m['target']}",
			{"warehouse": m["target"], "title": f"{m['item_code']} → {m['target']}", "qty": 0},
		)
		row["qty"] += m["qty"]
	return [{"key": k, "text": _("Bring {0}").format(f"{r.pop('qty'):g}"), **r} for k, r in out.items()]


def _putaways():
	"""What stands in the From Warehouse of a WMS Settings, where the goods arrive."""
	if not frappe.has_permission("Stock Entry", "create"):
		return []
	sources = set(
		frappe.get_all(
			"WMS Settings", {"default_putaway_source": ["is", "set"]}, pluck="default_putaway_source"
		)
	)
	sources = frappe.get_list("Warehouse", {"name": ["in", list(sources) or [""]]}, pluck="name")
	return [
		{
			"key": f"{b.item_code}|{b.warehouse}",
			"warehouse": b.warehouse,
			"title": b.item_code,
			"text": _("{0} to put away from {1}").format(f"{flt(b.actual_qty):g}", b.warehouse),
		}
		for b in frappe.get_all(
			"Bin",
			{"warehouse": ["in", sources or [""]], "actual_qty": [">", 0]},
			["item_code", "warehouse", "actual_qty"],
			order_by="modified",
		)
	]


def _counts():
	return [
		{"key": c.name, "warehouse": c.location, "title": c.location, "text": c.name}
		for c in frappe.get_list(
			"Cycle Count",
			filters={"docstatus": 0, "status": "Counting"},
			fields=["name", "location"],
			order_by="creation",
			limit_page_length=0,
		)
	]


def _open(warehouse=None):
	found = {"Pick": _picks(), "Refill": _refills(warehouse), "Put Away": _putaways(), "Count": _counts()}
	on = _on({r["warehouse"] for rows in found.values() for r in rows})
	inside = _inside(warehouse)
	# goods in Goods In belong to no floor yet, so an area does not hide them
	return {
		kind: [
			r
			for r in rows
			if r["warehouse"] in on and (inside is None or kind == "Put Away" or r["warehouse"] in inside)
		]
		for kind, rows in found.items()
	}


def _taken():
	return {
		(t.kind, t.key): t
		for t in frappe.get_all(
			"Warehouse Task",
			{"until": [">", now_datetime()]},
			["name", "kind", "reference_key as `key`", "assigned_to", "until"],
			order_by="creation",
		)
	}


@frappe.whitelist()
def get_tasks(warehouse: str | None = None):
	"""What there is to do, in the order of the settings: mine first, then free, then what others are doing."""
	_require_view_permission()
	if not frappe.db.exists("WMS Settings", {"enable_task_queue": 1}):
		frappe.throw(_("The task queue is not enabled in WMS Settings."), frappe.PermissionError)
	settings, taken, me = settings_for(warehouse), _taken(), frappe.session.user
	wanted = [k.strip() for k in (settings.task_order or "").splitlines() if k.strip() in KINDS]
	rows = []
	open_tasks = _open(warehouse)
	for kind in [*wanted, *(k for k in KINDS if k not in wanted)]:
		for r in open_tasks[kind]:
			t = taken.get((kind, r["key"]))
			rows.append(
				{
					"kind": kind,
					**r,
					"by": t.assigned_to if t else None,
					"by_name": frappe.utils.get_fullname(t.assigned_to) if t else None,
					"mine": bool(t and t.assigned_to == me),
				}
			)
	rows.sort(key=lambda r: 0 if r["mine"] else 2 if r["by"] else 1)
	return {"rows": rows, "can_assign": bool(frappe.has_permission("Warehouse Task", "write"))}


@frappe.whitelist(methods=["POST"])
def take(kind: str, key: str, user: str | None = None):
	"""Take a task, or as a supervisor give it to somebody. It is free again after the hours in the settings."""
	user = user or frappe.session.user
	row = next((r for r in _open().get(kind, []) if r["key"] == key), None)
	if not row:
		frappe.throw(_("This is done already, or the task queue is switched off. Refresh the list."))
	supervisor = frappe.has_permission("Warehouse Task", "write")
	if user != frappe.session.user:
		if not supervisor:
			frappe.throw(_("Only a supervisor may give a task to somebody else."), frappe.PermissionError)
		if not frappe.db.exists("User", {"name": user, "enabled": 1}):
			frappe.throw(_("Choose a user who can sign in."))
	# one at a time: two people tapping the same task at once must not both get it
	frappe.db.get_value("WMS Settings", settings_for(row["warehouse"]).name, "name", for_update=True)
	now = _taken().get((kind, key))
	if now and now.assigned_to != user and not supervisor:
		frappe.throw(_("{0} is doing this already.").format(frappe.utils.get_fullname(now.assigned_to)))
	if now:
		frappe.delete_doc("Warehouse Task", now.name, ignore_permissions=True, force=True)
	return (
		frappe.get_doc(
			doctype="Warehouse Task",
			kind=kind,
			reference_key=key,
			location=row["warehouse"],
			assigned_to=user,
			until=add_to_date(now_datetime(), hours=flt(settings_for(row["warehouse"]).task_hours) or 4),
		)
		.insert()
		.name
	)


@frappe.whitelist(methods=["POST"])
def drop(kind: str, key: str):
	"""Put a task back on the list."""
	now = _taken().get((kind, key))
	if not now:
		return
	if now.assigned_to != frappe.session.user and not frappe.has_permission("Warehouse Task", "write"):
		frappe.throw(_("This task is not yours."), frappe.PermissionError)
	frappe.delete_doc("Warehouse Task", now.name, ignore_permissions=True, force=True)
