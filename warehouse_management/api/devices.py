"""Shelf sensors and exit gates: weighing shelves, RFID readers and cameras that say what stands on a shelf, and gates
that say which serial nos go out.

A device sends JSON, signed with the secret of its Shelf Device, to devices.report:
	{"time": <unix time>, "counts": {"<item code or barcode>": <how many are there>}}   a Shelf Sensor
	{"time": <unix time>, "serials": ["<serial no>", …]}                               an Exit Gate
with the headers X-WMS-Device (its name) and X-WMS-Hmac-Sha256 (base64 of the HMAC-SHA256 of the body)."""

import base64
import hashlib
import hmac
import time

import frappe
from frappe import _
from frappe.utils import cint, strip_html
from werkzeug.wrappers import Response

from warehouse_management.api import shop
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

LATE = 600  # seconds a message may be old, or a device's clock be wrong
MOST = 500  # items or serial nos in one message
LARGEST = 100_000  # bytes


# A device cannot sign in: the signature is checked before the message is read.
# nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
@frappe.whitelist(allow_guest=True, methods=["POST"])
def report():
	headers = frappe.request.headers
	if cint(frappe.request.content_length) > LARGEST:
		return Response(status=413)
	body = frappe.request.get_data()
	name = frappe.db.get_value("Shelf Device", {"name": headers.get("X-WMS-Device") or ""})
	device = frappe.get_doc("Shelf Device", name) if name else None
	secret = device.get_password("secret", raise_exception=False) if device else None
	signed = base64.b64encode(hmac.new((secret or "").encode(), body, hashlib.sha256).digest())
	if not secret or not hmac.compare_digest(signed, (headers.get("X-WMS-Hmac-Sha256") or "").encode()):
		return Response(status=401)
	if not is_on(device):
		return Response(status=404)
	try:
		message = frappe.parse_json(body.decode())
		sent = cint(message.get("time"))
	except (ValueError, AttributeError):
		return Response(status=400)
	# each message once, and in order: one that was recorded on the way cannot be sent again
	last = frappe.db.get_value("Shelf Device", name, "last_at", for_update=True)
	if abs(time.time() - sent) > LATE or sent <= cint(last):
		return Response(status=409)
	frappe.db.set_value("Shelf Device", name, "last_at", sent, update_modified=False)
	frappe.enqueue(process, queue="short", enqueue_after_commit=True, name=name, message=message)
	return Response(status=200)


def is_on(device):
	return cint(device.enabled) and cint(settings_for(device.location).get("enable_shelf_devices"))


def process(name, message):
	"""Background job: do what the device reported, with the rights of the user it acts as."""
	device, user = frappe.get_doc("Shelf Device", name), frappe.session.user
	if not is_on(device):
		return
	frappe.db.savepoint("shelf_device")
	try:
		# only that user or a System Manager can choose them
		frappe.set_user(device.acts_as)  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
		text = (_gate if device.kind == "Exit Gate" else _shelf)(device, message)
	except Exception as e:
		frappe.db.rollback(save_point="shelf_device")
		frappe.clear_messages()
		text = _("Refused: {0}").format(strip_html(str(e))[:500] or type(e).__name__)
	finally:
		frappe.set_user(user)  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
	frappe.db.set_value("Shelf Device", name, "last_message", text, update_modified=False)


def _shelf(device, message):
	counts = message.get("counts")
	if not isinstance(counts, dict) or not 0 < len(counts) <= MOST:
		frappe.throw(_("The message has no counts."))
	items = {}
	for code, qty in counts.items():
		item = frappe.db.get_value("Item Barcode", {"barcode": code}, "parent") or code
		if not isinstance(qty, int | float) or qty < 0:
			frappe.throw(_("Qty cannot be negative."))
		items[item] = items.get(item, 0) + qty
	shop.record_counts(device.location, items, device.name)
	return _("{0} item(s) counted").format(len(items))


def _gate(device, message):
	"""A serial no that is still in stock, and on no till's sale, is going out unpaid."""
	from erpnext.stock.doctype.serial_no.serial_no import get_pos_reserved_serial_nos

	serials = message.get("serials")
	if not isinstance(serials, list) or not 0 < len(serials) <= MOST:
		frappe.throw(_("The message has no serial nos."))
	found = frappe.get_all(
		"Serial No",
		{"name": ["in", [str(s) for s in serials]], "warehouse": ["is", "set"]},
		["name", "item_code", "warehouse"],
	)
	unpaid = [
		s
		for s in found
		if s.name
		not in (get_pos_reserved_serial_nos({"item_code": s.item_code, "warehouse": s.warehouse}) or [])
	]
	alarms = 0
	for s in unpaid:
		text = _("{0} ({1}) passed {2} and is not sold.").format(s.name, s.item_code, device.name)
		if frappe.db.exists("Warehouse Problem", {"status": "Open", "description": text}):
			continue  # the gate sees it again and again
		frappe.get_doc(
			doctype="Warehouse Problem",
			problem_type="Left without being sold",
			location=device.location,
			description=text,
			item_code=s.item_code,
		).insert()
		alarms += 1
	return _("{0} serial no(s) passed, {1} new alarm(s)").format(len(serials), alarms)
