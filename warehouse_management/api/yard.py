"""A yard of vehicles: the serial nos of ERPNext are the vehicles, the levels of a parking floor are the bays.

A Yard Vehicle adds what ERPNext does not keep: registration, status, where the key hangs. Where a vehicle stands is
always its stock, so it is moved with an ordinary stock transfer. Off until Enable Vehicle Yard is ticked in the WMS
Settings the place follows."""

import re

import frappe
from frappe import _
from frappe.utils import cint, date_diff, now_datetime, nowdate

from warehouse_management.api.insights import _where_enabled
from warehouse_management.api.scan import post_transfer
from warehouse_management.api.warehouse_3d import (
	_locate,
	_permitted_warehouses,
	_require_view_permission,
	settings_for_name,
)
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import (
	fieldnames,
	settings_for,
	settings_names,
)

DOCTYPE = "Yard Vehicle"
DEFAULT_STATUSES = ("Arrived", "In check", "Ready", "Sold", "On hold")
COLORS = ("#38bdf8", "#a78bfa", "#4ade80", "#facc15", "#ef4444", "#fb923c", "#f472b6", "#94a3b8")
CAN_CHANGE = ("status", "registration_no", "key_place", "odometer", "belongs_to", "note")


def is_on(settings):
	return cint(settings.get("enable_vehicle_yard"))


def statuses(settings):
	return fieldnames(settings.get("yard_statuses")) or list(DEFAULT_STATUSES)


def plate(text):
	"""A registration as it is compared: MH 12-ab 1234 and MH12AB1234 are the same."""
	return re.sub(r"[\W_]+", "", text or "").upper()


def _require(warehouse):
	settings = settings_for(warehouse)
	if not is_on(settings):
		frappe.throw(_("The vehicle yard is not enabled in WMS Settings here."), frappe.PermissionError)
	return settings


def _in_since(serials):
	"""{serial no: when it last came into stock}, moves within the stock left out."""
	return dict(
		frappe.db.sql(
			"""
			SELECT e.serial_no, MAX(b.creation) FROM `tabSerial and Batch Entry` e
			JOIN `tabSerial and Batch Bundle` b ON b.name = e.parent
			WHERE e.serial_no IN %(serials)s AND b.type_of_transaction = 'Inward'
				AND b.docstatus = 1 AND b.is_cancelled = 0
				AND NOT EXISTS (
					SELECT 1 FROM `tabSerial and Batch Entry` e2
					JOIN `tabSerial and Batch Bundle` b2 ON b2.name = e2.parent
					WHERE e2.serial_no = e.serial_no AND b2.voucher_no = b.voucher_no
						AND b2.type_of_transaction = 'Outward' AND b2.is_cancelled = 0
				)
			GROUP BY e.serial_no
		""",
			{"serials": tuple(serials) or ("",)},
		)
	)


@frappe.whitelist()
def find(code: str):
	"""A scan in the yard: a bay to put the vehicle on, else a vehicle by its serial no (VIN) or registration."""
	_require_view_permission()
	code = (code or "").strip()
	serial = frappe.db.exists("Serial No", code) or frappe.db.get_value(
		DOCTYPE, {"registration_no": plate(code) or "-"}
	)
	if serial:
		return {"kind": "vehicle", **get_vehicle(serial)}
	from warehouse_management.api.scan import resolve

	found = resolve(code)
	if found["kind"] != "location":
		frappe.throw(_("Scan a vehicle or a bay."))
	return found


@frappe.whitelist()
def get_vehicle(serial_no: str):
	frappe.has_permission("Serial No", "read", serial_no, throw=True)
	serial = frappe.db.get_value(
		"Serial No", serial_no, ["item_code", "item_name", "warehouse"], as_dict=True
	)
	if not serial.warehouse:
		frappe.throw(_("{0} is not in the yard.").format(frappe.bold(serial_no)))
	settings = _require(serial.warehouse)
	frappe.has_permission("Warehouse", "read", serial.warehouse, throw=True)
	more = frappe.db.get_value(DOCTYPE, serial_no, CAN_CHANGE, as_dict=True) or frappe._dict()
	loc = _locate([serial.warehouse])[serial.warehouse]
	since = _in_since([serial_no]).get(serial_no)
	return {
		"serial_no": serial_no,
		"item_code": serial.item_code,
		"item_name": serial.item_name,
		"bay": serial.warehouse,
		"place": [p for p in (loc["floor_name"], *loc["zone_path"], loc["slot_label"]) if p],
		"days": date_diff(nowdate(), since) if since else None,
		"long": cint(settings.get("yard_long_days")),
		"statuses": statuses(settings),
		**{f: more.get(f) for f in CAN_CHANGE},
	}


@frappe.whitelist(methods=["POST"])
def set_vehicle(serial_no: str, values: str | dict):
	"""Write down what changed about a vehicle. The first change makes its Yard Vehicle."""
	values = frappe.parse_json(values)
	_require(frappe.db.get_value("Serial No", serial_no, "warehouse"))
	if frappe.db.exists(DOCTYPE, serial_no):
		doc = frappe.get_doc(DOCTYPE, serial_no)
	else:
		doc = frappe.new_doc(DOCTYPE, serial_no=serial_no)
	doc.update({f: values[f] for f in CAN_CHANGE if f in values})
	doc.save()
	return get_vehicle(serial_no)


@frappe.whitelist(methods=["POST"])
def move(serial_no: str, bay: str):
	"""Drive a vehicle to another bay."""
	serial = frappe.db.get_value(
		"Serial No", serial_no, ["item_code", "warehouse"], as_dict=True, for_update=True
	)
	if not serial or not serial.warehouse:
		frappe.throw(_("{0} is not in the yard.").format(frappe.bold(serial_no)))
	_require(serial.warehouse)
	if serial.warehouse == bay:
		frappe.throw(_("{0} stands there already.").format(serial_no))
	line = {"item_code": serial.item_code, "qty": 1, "serial_no": serial_no, "target": bay}
	return post_transfer(serial.warehouse, [line], _("Moved in the yard"))


def follow_gate(gate):
	"""A vehicle that came in through the gate starts with the first status."""
	settings = settings_for(gate.warehouse)
	if gate.entry_type != "In" or not gate.serial_no or not is_on(settings):
		return
	if frappe.db.exists(DOCTYPE, gate.serial_no):
		doc = frappe.get_doc(DOCTYPE, gate.serial_no)
	else:
		doc = frappe.new_doc(DOCTYPE, serial_no=gate.serial_no)
	doc.status = statuses(settings)[0]
	doc.save(ignore_permissions=True)  # part of the gate entry, which the user was allowed to submit


# ── on the map (the hooks this app offers to others, used by itself) ──


def badges(levels, serials):
	"""{bay: [{label, color}]}: status and registration, and how long it stands there when that is too long."""
	levels = [lv for lv in levels if serials.get(lv)]
	if not levels:
		return {}
	ws = settings_names(levels)
	on = {lv: s for lv in levels if is_on(s := settings_for_name(ws.get(lv)))}
	all_ = [sn for lv in on for sn in serials[lv]]
	if not all_:
		return {}
	known = {
		v.name: v
		for v in frappe.get_all(DOCTYPE, {"name": ["in", all_]}, ["name", "status", "registration_no"])
	}
	since = _in_since(all_)
	out = {}
	for lv, settings in on.items():
		long = cint(settings.get("yard_long_days"))
		for sn in serials[lv]:
			v = known.get(sn) or frappe._dict()
			mine = out.setdefault(lv, [])
			mine += [{"label": text, "color": "blue"} for text in (v.registration_no, v.status) if text]
			days = date_diff(nowdate(), since[sn]) if since.get(sn) else 0
			if long and days > long:
				mine.append({"label": _("{0} days").format(days), "color": "red"})
	return out


def search(query):
	"""Vehicles by registration, for the search of the map."""
	key = plate(query)
	if len(key) < 2 or not frappe.has_permission("Serial No", "read"):
		return []
	found = frappe.get_all(
		DOCTYPE,
		{"registration_no": ["like", f"%{key}%"]},
		["name", "registration_no"],
		limit=20,
	)
	where = {
		s.name: s
		for s in frappe.get_all(
			"Serial No",
			{"name": ["in", [v.name for v in found] or [""]], "warehouse": ["is", "set"]},
			["name", "item_code", "warehouse"],
		)
	}
	on = set(_where_enabled([s.warehouse for s in where.values()], is_on))
	return [
		{
			"kind": "Vehicle",
			"ref": v.registration_no,
			"item": where[v.name].item_code,
			"warehouse": where[v.name].warehouse,
			"qty": 1,
		}
		for v in found
		if v.name in where and where[v.name].warehouse in on
	]


def status_colors(levels, level_of, settings):
	"""Colour by: the status of the vehicle on each bay, in the order of the list in WMS Settings."""
	names = statuses(settings)
	last = len(COLORS) - 1
	legend = [(COLORS[min(i, last)], name) for i, name in enumerate(names)] + [(COLORS[last], _("No status"))]
	rows = frappe.get_all("Serial No", {"warehouse": ["in", list(level_of) or [""]]}, ["name", "warehouse"])
	status = dict(
		frappe.get_all(
			DOCTYPE, {"name": ["in", [r.name for r in rows] or [""]]}, ["name", "status"], as_list=True
		)
	)
	out = {}
	for r in rows:
		mine = status.get(r.name)
		index = names.index(mine) if mine in names else len(names)
		level = level_of[r.warehouse]
		if level not in out or index > out[level][0]:
			out[level] = [index, mine or _("No status")]
	return legend, out


# ── the report ─────────────────────────────────────────────


def vehicles(filters):
	"""Every vehicle in the yards of a company, the longest there first."""
	_require_view_permission()
	allowed = _permitted_warehouses()
	bays = frappe.get_all(
		"Warehouse",
		{"company": filters.company, "wt_warehouse_type": "Level", "disabled": 0},
		pluck="name",
	)
	on = _where_enabled([b for b in bays if b in allowed], is_on)
	if not on:
		if not frappe.db.exists("WMS Settings", {"enable_vehicle_yard": 1}):
			frappe.throw(_("The vehicle yard is not enabled in WMS Settings."), frappe.PermissionError)
		return []
	rows = frappe.get_list(
		"Serial No",
		filters={"warehouse": ["in", on]},
		fields=["name as serial_no", "item_code", "item_name", "warehouse as bay"],
		limit_page_length=0,
	)
	names = [r.serial_no for r in rows]
	more = {
		v.name: v
		for v in frappe.get_all(
			DOCTYPE, {"name": ["in", names or [""]]}, ["name", "status_since", *CAN_CHANGE]
		)
	}
	since = _in_since(names)
	out = []
	for r in rows:
		v = more.get(r.serial_no) or frappe._dict()
		if filters.get("status") and v.status != filters.status:
			continue
		r.update({f: v.get(f) for f in CAN_CHANGE})
		r.days = date_diff(nowdate(), since[r.serial_no]) if since.get(r.serial_no) else None
		r.status_days = date_diff(now_datetime(), v.status_since) if v.status_since else None
		out.append(r)
	return sorted(out, key=lambda r: -(r.days or 0))
