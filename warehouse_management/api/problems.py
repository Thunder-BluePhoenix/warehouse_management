"""Problem pins and damage photos: what is wrong in the warehouse, where, and who fixes it.

A report is a Warehouse Problem; its photos are ordinary private attachments. Both features are off until ticked in the
WMS Settings the place follows, which the document itself checks (see WarehouseProblem)."""

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.warehouse_3d import _floor_bounds, _locate, _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
)

DOCTYPE = "Warehouse Problem"
DEFAULT_TYPES = ("Broken rack", "Leak", "Damaged goods", "Blocked aisle", "Other")
IMAGES = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def default_assignee(location):
	"""Who gets a problem that names nobody: the person responsible for the place, else the one in WMS Settings."""
	from warehouse_management.api.owners import responsible_for

	person = responsible_for(location) or settings_for(location).get("problem_assignee")
	if person and frappe.db.get_value("User", person, "enabled"):
		# somebody who cannot open problems must not stop one from being reported
		return person if frappe.has_permission(DOCTYPE, "read", user=person) else None


@frappe.whitelist()
def get_report_form(location: str | None = None):
	"""What the report dialog offers at a place."""
	frappe.has_permission(DOCTYPE, "create", throw=True)
	if location:
		frappe.has_permission("Warehouse", "read", location, throw=True)
	person = default_assignee(location)
	return {
		"types": fieldnames(settings_for(location).get("problem_types")) or list(DEFAULT_TYPES),
		# a User field does not accept Administrator; left empty, the report still goes there
		"assigned_to": None if person == "Administrator" else person,
	}


@frappe.whitelist(methods=["POST"])
def report(
	problem_type: str,
	location: str | None = None,
	description: str | None = None,
	assigned_to: str | None = None,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
	item_code: str | None = None,
):
	"""Report a problem at a place, or damaged goods on a receipt. The photos are uploaded to it afterwards."""
	return (
		frappe.get_doc(
			doctype=DOCTYPE,
			problem_type=problem_type,
			location=location,
			description=description,
			assigned_to=assigned_to,
			reference_doctype=reference_doctype,
			reference_name=reference_name,
			item_code=item_code,
		)
		.insert()
		.name
	)


@frappe.whitelist(methods=["POST"])
def mark_fixed(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.status = "Fixed"
	doc.save()


@frappe.whitelist()
def get_problems(warehouse: str):
	"""The open problems at and under `warehouse`, the most urgent first. Damage reports are claims, not places to
	go to, so they are not pinned."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", warehouse, throw=True)
	if not frappe.has_permission(DOCTYPE, "read"):
		return []
	b = _floor_bounds(warehouse)
	places = {
		w.name: w.warehouse_name
		for w in frappe.get_list(
			"Warehouse",
			filters={"lft": [">=", b.lft], "rgt": ["<=", b.rgt]},
			fields=["name", "warehouse_name"],
			limit_page_length=0,
		)
	}
	rows = frappe.get_list(
		DOCTYPE,
		filters={
			"status": "Open",
			"location": ["in", list(places) or [""]],
			"reference_name": ["is", "not set"],
		},
		fields=["name", "problem_type", "description", "location", "assigned_to", "due_date", "owner"],
		order_by="due_date, creation",
		limit_page_length=0,
	)
	on = set(_where_enabled(list({r.location for r in rows}), lambda s: cint(s.get("enable_problem_pins"))))
	rows = [r for r in rows if r.location in on]
	where = _locate(list(on))
	photos = {}
	for f in frappe.get_all(
		"File",
		{"attached_to_doctype": DOCTYPE, "attached_to_name": ["in", [r.name for r in rows] or [""]]},
		["attached_to_name", "file_url"],
		order_by="creation",
	):
		if (f.file_url or "").lower().endswith(IMAGES):
			photos.setdefault(f.attached_to_name, []).append(f.file_url)
	return [
		{
			"name": r.name,
			"type": r.problem_type,
			"description": r.description,
			"location": r.location,
			"label": places[r.location],
			"floor": where[r.location]["floor"],
			"slot": where[r.location]["slot"],
			"assigned_to": frappe.utils.get_fullname(r.assigned_to) if r.assigned_to else None,
			"reported_by": frappe.utils.get_fullname(r.owner),
			"due": r.due_date,
			"overdue": bool(r.due_date and getdate(r.due_date) < getdate(nowdate())),
			"photos": photos.get(r.name, []),
		}
		for r in rows
	]


@frappe.whitelist()
def get_place(location: str):
	"""Where the map opens for a problem: its own level, else the first level at the place."""
	_require_view_permission()
	frappe.has_permission("Warehouse", "read", location, throw=True)
	b = _floor_bounds(location)
	level = frappe.get_list(
		"Warehouse",
		filters={
			"lft": [">=", b.lft],
			"rgt": ["<=", b.rgt],
			"wt_warehouse_type": "Level",
			"disabled": 0,
		},
		order_by="lft",
		pluck="name",
		limit=1,
	)
	loc = _locate(level).get(level[0]) if level else None
	if not loc or not loc["floor"] or not loc["slot"]:
		frappe.throw(_("{0} is not on the warehouse map.").format(location))
	return {"floor": loc["floor"], "slot": loc["slot"], "level": level[0]}


@frappe.whitelist()
def get_damage(doctype: str, name: str):
	"""For the Report Damage button on a receipt: is it enabled there, where the goods are, how many reports exist."""
	receipt = frappe.get_doc(doctype, name)
	receipt.check_permission("read")
	location = (
		receipt.get("warehouse")
		or receipt.get("set_warehouse")
		or next((r.warehouse for r in receipt.get("items") or [] if r.warehouse), None)
	)
	return {
		"enabled": bool(
			cint(settings_for(location).get("enable_damage_photos"))
			and frappe.has_permission(DOCTYPE, "create")
		),
		"location": location,
		"items": [receipt.item_code]
		if receipt.get("item_code")
		else list(dict.fromkeys(r.item_code for r in receipt.get("items") or [])),
		"reports": frappe.db.count(DOCTYPE, {"reference_doctype": doctype, "reference_name": name}),
	}
