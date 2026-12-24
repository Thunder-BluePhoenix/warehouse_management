"""Courier labels: one Courier Parcel per box, with a printed label, and a scan when the courier takes it.

The tracking number is the courier's: scanned from a sticker of theirs, or the next one from the list they gave
(Courier). Nothing is sent to a courier from here. Off until Enable Courier Labels is ticked in the WMS Settings of the
place the goods ship from."""

import re

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt, now_datetime
from markupsafe import Markup

from warehouse_management.api.warehouse_3d import _require_view_permission
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

TRACKING = re.compile(r"[\x21-\x7e]{4,60}")  # what a Code 128 barcode can carry, without spaces
QUIET = 10  # white space a scanner needs beside the bars, in bar widths


def settings_of(note):
	return settings_for(next((r.warehouse for r in note.items if r.warehouse), None))


def _note(delivery_note):
	note = frappe.get_doc("Delivery Note", delivery_note)
	note.check_permission("read")
	if not cint(settings_of(note).get("enable_courier_labels")):
		frappe.throw(_("Courier labels are not enabled in WMS Settings here."), frappe.PermissionError)
	if note.docstatus == 2 or note.is_return:
		frappe.throw(_("{0} is not a delivery that ships.").format(delivery_note))
	return note


@frappe.whitelist()
def get_boxes(delivery_note: str):
	"""The boxes of a delivery (its closed packages, or one box when it was not packed here), each with its parcel."""
	_require_view_permission()
	note = _note(delivery_note)
	slips = frappe.get_all(
		"Packing Slip",
		{"delivery_note": note.name, "docstatus": 1},
		["name", "from_case_no", "gross_weight_pkg", "net_weight_pkg"],
		order_by="from_case_no",
	)
	parcels = {
		p.packing_slip or "": p
		for p in frappe.get_list(
			"Courier Parcel",
			filters={"delivery_note": note.name, "status": ["!=", "Cancelled"]},
			fields=["name", "packing_slip", "courier", "tracking_no", "status"],
		)
	}
	boxes = [
		{"slip": s.name, "no": s.from_case_no, "weight": flt(s.gross_weight_pkg) or flt(s.net_weight_pkg)}
		for s in slips
	] or [{"slip": None, "no": 1, "weight": flt(note.total_net_weight)}]
	return {
		"name": note.name,
		"customer": note.customer_name,
		"shipped": note.docstatus == 1,
		"total": flt(note.rounded_total) or flt(note.grand_total),
		"currency": note.currency,
		"boxes": [{**b, "parcel": parcels.get(b["slip"] or "")} for b in boxes],
		"couriers": frappe.get_list("Courier", {"disabled": 0}, pluck="name", order_by="name"),
	}


@frappe.whitelist(methods=["POST"])
def make_parcel(
	delivery_note: str,
	courier: str,
	packing_slip: str | None = None,
	tracking_no: str | None = None,
	weight: float = 0,
	cash: float = 0,
):
	"""A parcel for one box, ready to print its label. Without a tracking no it gets the courier's next one."""
	note = _note(delivery_note)
	boxes = get_boxes(delivery_note)["boxes"]
	box = next((b for b in boxes if (b["slip"] or "") == (packing_slip or "")), None)
	if not box:
		frappe.throw(_("This box is not on {0}.").format(delivery_note))
	# one label per box, also when the button is pressed twice at the same moment
	frappe.db.get_value("Delivery Note", note.name, "name", for_update=True)
	if frappe.db.exists(
		"Courier Parcel",
		{
			"delivery_note": note.name,
			"packing_slip": packing_slip or ["is", "not set"],
			"status": ["!=", "Cancelled"],
		},
	):
		frappe.throw(_("This box has a label already."))
	tracking_no = (tracking_no or "").strip() or next_number(courier)
	parcel = frappe.get_doc(
		doctype="Courier Parcel",
		delivery_note=note.name,
		packing_slip=packing_slip or None,
		box_no=boxes.index(box) + 1,
		boxes=len(boxes),
		courier=courier,
		tracking_no=tracking_no,
		weight=flt(weight) or box["weight"],
		cash_on_delivery=flt(cash),
		currency=note.currency,
		customer_name=note.customer_name,
		ship_to=plain(note.shipping_address or note.address_display),
		phone=note.contact_mobile,
		sent_by=plain(note.company_address_display),
		company=note.company,
	).insert()
	return parcel.name


def next_number(courier):
	"""Take the first number of the list the courier gave."""
	numbers = (frappe.db.get_value("Courier", courier, "numbers", for_update=True) or "").split()
	while numbers:
		number = numbers.pop(0)
		if not frappe.db.exists("Courier Parcel", {"tracking_no": number}):
			frappe.db.set_value("Courier", courier, "numbers", "\n".join(numbers))
			return number
	frappe.throw(
		_(
			"{0} has no tracking numbers left. Scan one from a sticker, or add new ones to the Courier."
		).format(courier)
	)


@frappe.whitelist()
def find(code: str):
	"""A scan at the courier desk: a parcel by its tracking no, else a Delivery Note or one of its packages."""
	_require_view_permission()
	code = (code or "").strip()
	parcel = frappe.db.get_value("Courier Parcel", {"tracking_no": code, "status": ["!=", "Cancelled"]})
	if parcel:
		return {"kind": "parcel", "name": parcel}
	note = frappe.db.exists("Delivery Note", code) or frappe.db.get_value(
		"Packing Slip", code, "delivery_note"
	)
	if not note:
		frappe.throw(_("Scan a Delivery Note, a Packing Slip or a courier label."))
	return {"kind": "note", "name": note}


@frappe.whitelist(methods=["POST"])
def hand_over(parcel: str):
	"""The courier takes this parcel."""
	frappe.db.get_value("Courier Parcel", parcel, "name", for_update=True)
	doc = frappe.get_doc("Courier Parcel", parcel)
	note = _note(doc.delivery_note)
	if doc.status != "Ready":
		frappe.throw(_("{0} is {1} already.").format(doc.tracking_no, _(doc.status)))
	if note.docstatus != 1:
		frappe.throw(
			_("Submit {0} first: its goods are still in your stock.").format(note.name),
			title=_("Not shipped yet"),
		)
	doc.update(
		{"status": "Handed Over", "handed_over_on": now_datetime(), "handed_over_by": frappe.session.user}
	)
	doc.save()
	return {"tracking_no": doc.tracking_no, "courier": doc.courier, "left": len(waiting(doc.courier))}


@frappe.whitelist(methods=["POST"])
def cancel_parcel(parcel: str):
	doc = frappe.get_doc("Courier Parcel", parcel)
	doc.status = "Cancelled"
	doc.save()


@frappe.whitelist()
def waiting(courier: str | None = None):
	"""Parcels with a label that wait for the courier, the oldest first."""
	rows = frappe.get_list(
		"Courier Parcel",
		filters={"status": "Ready", **({"courier": courier} if courier else {})},
		fields=["name", "tracking_no", "courier", "customer_name", "delivery_note", "box_no", "boxes"],
		order_by="courier, creation",
		limit_page_length=200,
	)
	return rows


# ── the label ──────────────────────────────────────────────


def plain(address):
	"""An address as plain lines (ERPNext keeps the shown address as HTML)."""
	text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", address or "", flags=re.I)
	lines = [frappe.utils.strip_html(line).strip() for line in text.splitlines()]
	return "\n".join(line for line in lines if line)


def wm_barcode_svg(value, height_mm=18):
	"""Jinja: a Code 128 barcode as SVG, as wide as the label lets it be."""
	from barcode import Code128

	modules = Code128(str(value)).build()[0]  # "11010010…": a bar for each run of 1
	bars = "".join(
		f'<rect x="{run.start() + QUIET}" width="{len(run[0])}" height="10"/>'
		for run in re.finditer("1+", modules)
	)
	wide = len(modules) + 2 * QUIET
	return Markup(
		f'<svg viewBox="0 0 {wide} 10" preserveAspectRatio="none" role="img" '
		f'aria-label="{escape_html(str(value))}" shape-rendering="crispEdges" '
		f'style="width:100%;max-width:{wide * 0.5:g}mm;height:{flt(height_mm):g}mm">{bars}</svg>'
	)


def wm_courier_label_size(delivery_note):
	settings = settings_of(frappe.get_doc("Delivery Note", delivery_note))
	return frappe._dict(
		width=flt(settings.get("courier_label_width")) or 100,
		height=flt(settings.get("courier_label_height")) or 150,
	)
