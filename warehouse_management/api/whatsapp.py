""" "Where is item X?" on WhatsApp, answered with quantity and location.

Meta calls `webhook` for each message to the business number. Only the numbers listed in the default WMS Settings get an
answer, each with the permissions of the user next to it."""

import hashlib
import hmac
import re

import frappe
import requests
from frappe import _
from frappe.utils import cint, flt
from werkzeug.wrappers import Response

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

ASKED = re.compile(r"^\s*(where\s+(is|are)|find|locate)?\s*(the\s+)?(item\s+)?", re.IGNORECASE)


def _settings():
	settings = settings_for()
	return settings if cint(settings.get("enable_whatsapp")) else None


def _digits(number):
	return re.sub(r"\D", "", number or "")


# Meta cannot sign in: a GET needs the verify token, a POST the signature, before anything is done.
# nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def webhook():
	settings = _settings()
	if not settings:
		return Response(status=404)
	if frappe.request.method == "GET":  # Meta checks the address once, when it is entered there
		args = frappe.request.args
		token = settings.get_password("whatsapp_verify_token", raise_exception=False) or ""
		if token and hmac.compare_digest(token.encode(), args.get("hub.verify_token", "").encode()):
			return Response(args.get("hub.challenge", ""), mimetype="text/plain")
		return Response(status=403)
	secret = settings.get_password("whatsapp_app_secret", raise_exception=False) or ""
	body = frappe.request.get_data()
	expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
	if not secret or not hmac.compare_digest(
		expected.encode(), frappe.request.headers.get("X-Hub-Signature-256", "").encode()
	):
		return Response(status=403)
	for sender, message_id, text in _messages(frappe.parse_json(body.decode())):
		seen = f"wms_whatsapp:{message_id}"
		if _user_of(settings, sender) and not frappe.cache.get_value(seen, expires=True):
			frappe.cache.set_value(
				seen, 1, expires_in_sec=86400
			)  # Meta repeats what it thinks was not received
			frappe.enqueue(reply, queue="short", enqueue_after_commit=True, sender=sender, text=text)
	return Response(status=200)


def _messages(payload):
	for entry in payload.get("entry") or []:
		for change in entry.get("changes") or []:
			for m in (change.get("value") or {}).get("messages") or []:
				if m.get("type") == "text" and m.get("from"):
					yield m["from"], m.get("id"), (m.get("text") or {}).get("body") or ""


def _user_of(settings, sender):
	return next(
		(
			p.user
			for p in settings.whatsapp_people or []
			if _digits(p.phone) == _digits(sender) and frappe.get_cached_value("User", p.user, "enabled")
		),
		None,
	)


def answer(text):
	"""The reply to a question, for the user whose session it is."""
	from warehouse_management.api.warehouse_3d import find_locations

	asked = ASKED.sub("", text, count=1).strip(" ?.!\n\t")
	if len(asked) < 2:
		return _("Ask for an item, serial no or batch. For example: Where is {0}?").format("BOLT-10")
	hits = [h for h in find_locations(asked) if h["kind"] in ("Item", "Serial No", "Batch")]
	if not hits:
		return _("{0} was not found in stock.").format(asked)
	best = [h for h in hits if (h["ref"] or "").lower() == asked.lower()] or hits
	by_item = {}
	for h in best:
		by_item.setdefault((h["kind"], h["ref"], h["item"]), []).append(h)
	lines = []
	for (kind, ref, item), places in list(by_item.items())[:3]:
		name, uom = frappe.get_cached_value("Item", item, ["item_name", "stock_uom"])
		title = name if kind == "Item" else f"{ref} ({name})"
		lines.append(f"{title}: {sum(flt(p['qty']) for p in places):g} {uom}")
		for p in sorted(places, key=lambda p: -flt(p["qty"]))[:5]:
			where = [p.get("floor_name"), p.get("slot_label"), p["warehouse"], p.get("tote"), p.get("note")]
			lines.append(f"- {flt(p['qty']):g}: " + " / ".join(w for w in where if w))
		if len(places) > 5:
			lines.append(_("- and {0} more places").format(len(places) - 5))
	if len(by_item) > 3:
		lines.append(_("{0} more matches: ask with the exact code.").format(len(by_item) - 3))
	return "\n".join(lines)


def reply(sender, text):
	"""Background job: answer one message."""
	settings = _settings()
	user = settings and _user_of(settings, sender)
	if not user:
		return
	# a background job; the user is the one a System Manager put next to this number
	frappe.set_user(user)  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
	try:
		message = answer(text)
	except frappe.PermissionError:
		message = _("You may not see the stock.")
	r = requests.post(
		f"https://graph.facebook.com/{settings.whatsapp_api_version or 'v27.0'}/{_digits(settings.whatsapp_phone_id)}/messages",
		headers={"Authorization": f"Bearer {settings.get_password('whatsapp_token')}"},
		json={
			"messaging_product": "whatsapp",
			"recipient_type": "individual",
			"to": _digits(sender),
			"type": "text",
			"text": {"preview_url": False, "body": message[:4000]},
		},
		timeout=20,
	)
	if not r.ok:  # without the number or the question: the log is read by others
		frappe.log_error("WhatsApp did not take the reply", r.text[:2000])
