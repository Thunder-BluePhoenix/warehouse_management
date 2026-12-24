"""Sales channels: orders from Shopify, or from anything that can send the same signed message, become Sales Orders, and
the shop is told what is really free to sell.

A shop's messages are signed with the secret of its Sales Channel. Nothing is asked of a channel, or sent to it, unless
Enable Sales Channels is ticked in the WMS Settings its warehouse follows."""

import base64
import hashlib
import hmac
import json
import re
import uuid

import frappe
import requests
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime, nowdate, strip_html
from werkzeug.wrappers import Response

from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

SHOP = re.compile(r"[a-z0-9][a-z0-9-]*\.myshopify\.com")
AT_ONCE = 100  # quantities in one call


def is_on(channel):
	return cint(channel.enabled) and cint(settings_for(channel.warehouse).get("enable_channels"))


# ── orders in ──────────────────────────────────────────────


# A shop cannot sign in: the signature is checked before the order is read.
# nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
@frappe.whitelist(allow_guest=True, methods=["POST"])
def webhook():
	"""orders/create and orders/cancelled. Shopify wants an answer within 5 seconds, so the order is only written down
	here and made in the background."""
	headers, body = frappe.request.headers, frappe.request.get_data()
	shop = headers.get("X-Shopify-Shop-Domain")
	name = frappe.db.get_value(
		"Sales Channel", {"shop_domain": shop} if shop else {"name": headers.get("X-WMS-Channel") or ""}
	)
	channel = frappe.get_doc("Sales Channel", name) if name else None
	secret = channel.get_password("secret", raise_exception=False) if channel else None
	signed = base64.b64encode(hmac.new((secret or "").encode(), body, hashlib.sha256).digest())
	sent = headers.get("X-Shopify-Hmac-Sha256") or headers.get("X-WMS-Hmac-Sha256") or ""
	if not secret or not hmac.compare_digest(signed, sent.encode()):
		return Response(status=401)
	if not is_on(channel):
		return Response(status=404)
	topic = headers.get("X-Shopify-Topic") or headers.get("X-WMS-Topic") or "orders/create"
	order = frappe.parse_json(body.decode())
	if topic not in ("orders/create", "orders/cancelled") or not order.get("id"):
		return Response(status=200)
	key = f"{channel.name}:{order['id']}"
	cancelled = topic == "orders/cancelled"
	if not frappe.db.exists("Channel Order", key):
		try:
			frappe.get_doc(
				doctype="Channel Order",
				order_key=key,
				channel=channel.name,
				order_no=str(order.get("name") or order["id"]),
				details=json.dumps(_what_matters(order), indent=1),
				cancelled=int(cancelled),
			).insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:  # sent twice at once
			return Response(status=200)
	elif cancelled:
		frappe.db.set_value("Channel Order", key, "cancelled", 1)
	else:
		return Response(status=200)  # sent again
	frappe.enqueue(process, queue="short", enqueue_after_commit=True, order_key=key)
	return Response(status=200)


def _what_matters(order):
	"""Only what a Sales Order needs: the buyer's name and address stay in the shop."""
	return {
		"currency": order.get("currency"),
		"lines": [
			{
				"sku": line.get("sku"),
				"title": line.get("title"),
				"qty": flt(line.get("current_quantity", line.get("quantity"))),
				"price": flt(line.get("price")),
				"off": sum(flt(d.get("amount")) for d in line.get("discount_allocations") or []),
			}
			for line in order.get("line_items") or []
		],
	}


def process(order_key):
	"""Background job: make the Sales Order, or cancel it. What goes wrong is kept on the Channel Order."""
	user = frappe.session.user
	doc = frappe.get_doc("Channel Order", order_key, for_update=True)
	channel = frappe.get_doc("Sales Channel", doc.channel)
	if not is_on(channel):
		return
	frappe.db.savepoint("channel_order")
	try:
		# a background job; that user's permissions apply, and only they or a System Manager can choose them
		frappe.set_user(channel.order_user)  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
		if doc.cancelled:
			_cancel(doc)
			status = "Cancelled"
		else:
			doc.sales_order = doc.sales_order or _make_order(channel, doc)
			status = "Done"
		values = {"status": status, "sales_order": doc.sales_order, "error": None}
	except Exception as e:
		frappe.db.rollback(save_point="channel_order")
		frappe.clear_messages()
		values = {"status": "Failed", "error": strip_html(str(e))[:1000] or type(e).__name__}
	finally:
		frappe.set_user(user)  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
	frappe.db.set_value("Channel Order", order_key, values)


def _item_of(sku):
	return sku and (
		frappe.db.get_value("Item", {"name": sku, "disabled": 0})
		or frappe.db.get_value("Item Barcode", {"barcode": sku}, "parent")
	)


def _make_order(channel, doc):
	order = json.loads(doc.details)
	lines = [line for line in order["lines"] if line["qty"] > 0]
	unknown = [line["sku"] or line["title"] or "?" for line in lines if not _item_of(line["sku"])]
	if unknown:
		frappe.throw(_("No item for the SKU {0}.").format(", ".join(unknown)))
	if not lines:
		frappe.throw(_("The order has no lines."))
	sale = frappe.get_doc(
		doctype="Sales Order",
		customer=channel.customer,
		company=channel.company,
		currency=order["currency"] or None,
		po_no=doc.order_no,
		transaction_date=nowdate(),
		delivery_date=add_days(nowdate(), cint(channel.delivery_days)),
		ignore_pricing_rule=1,
		items=[
			{
				"item_code": _item_of(line["sku"]),
				"qty": line["qty"],
				"rate": line["price"] - line["off"] / line["qty"],
				"price_list_rate": line["price"] - line["off"] / line["qty"],
				"warehouse": channel.order_warehouse,
				"delivery_date": add_days(nowdate(), cint(channel.delivery_days)),
			}
			for line in lines
		],
	).insert()
	if channel.submit_orders:
		sale.submit()
	return sale.name


def _cancel(doc):
	if not doc.sales_order:
		return
	sale = frappe.get_doc("Sales Order", doc.sales_order)
	if sale.docstatus == 0:
		sale.add_comment("Comment", _("Cancelled in the shop."))
	elif sale.docstatus == 1:
		if flt(sale.per_delivered) or flt(sale.per_picked):
			frappe.throw(_("{0} was cancelled in the shop, but it is picked already.").format(sale.name))
		sale.cancel()


@frappe.whitelist(methods=["POST"])
def retry(order_key: str):
	frappe.has_permission("Channel Order", "write", order_key, throw=True)
	frappe.enqueue(process, queue="short", enqueue_after_commit=True, order_key=order_key)


# ── stock out ──────────────────────────────────────────────


def free_stock(warehouse):
	"""{item: what may still be promised} under `warehouse`: not what is ordered, held, or waits for inspection."""
	b = frappe.db.get_value("Warehouse", warehouse, ["lft", "rgt"], as_dict=True)
	whs = frappe.get_all(
		"Warehouse",
		{
			"lft": [">=", b.lft],
			"rgt": ["<=", b.rgt],
			"is_group": 0,
			"disabled": 0,
			"is_rejected_warehouse": 0,
		},
		pluck="name",
	)
	free = {}
	for r in frappe.get_all(
		"Bin",
		{"warehouse": ["in", whs or [""]]},
		["item_code", "actual_qty", "reserved_qty", "reserved_stock"],
	):
		promised = max(flt(r.reserved_qty), flt(r.reserved_stock))
		free[r.item_code] = free.get(r.item_code, 0) + flt(r.actual_qty) - promised
	for h in frappe.get_all(
		"Stock Hold",
		{"warehouse": ["in", whs or [""]], "status": "Active", "expires_at": [">", now_datetime()]},
		["item_code", "qty"],
	):
		free[h.item_code] = free.get(h.item_code, 0) - flt(h.qty)
	return {item: max(q, 0) for item, q in free.items()}


@frappe.whitelist()
def get_stock(channel: str):
	"""For a channel that asks: {item: free quantity}. Sign in with the API key of a user who may read the channel."""
	doc = frappe.get_doc("Sales Channel", channel)
	doc.check_permission("read")
	if not is_on(doc):
		frappe.throw(_("This sales channel is switched off."), frappe.PermissionError)
	return free_stock(doc.warehouse)


def push_all():
	"""Scheduler, every 10 minutes."""
	for name in frappe.get_all(
		"Sales Channel", {"enabled": 1, "push_stock": 1, "channel_type": "Shopify"}, pluck="name"
	):
		frappe.enqueue(
			push_stock, queue="long", channel=name, job_id=f"wms_push_stock::{name}", deduplicate=True
		)


def push_stock(channel):
	"""Tell the shop the free quantity of every item where it changed since the last time."""
	doc = frappe.get_doc("Sales Channel", channel)
	if not is_on(doc) or not doc.push_stock:
		return
	# {sku: [inventory item id, quantity]}. Everything is sent afresh once a day, for what changed in the shop itself
	today = doc.last_pushed and getdate(doc.last_pushed) == getdate()
	known = json.loads(doc.pushed or "{}") if today else {}
	free = {item: int(q) for item, q in free_stock(doc.warehouse).items()}
	# an item whose stock is gone altogether is at zero now
	free.update({sku: 0 for sku in known if sku not in free})
	changed = [sku for sku, q in free.items() if (known.get(sku) or [None, None])[1] != q]
	try:
		for i in range(0, len(changed), AT_ONCE):
			part = changed[i : i + AT_ONCE]
			ids = {sku: known[sku][0] for sku in part if known.get(sku) and known[sku][0]}
			ids |= _find_ids(doc, [sku for sku in part if sku not in ids])
			if ids:
				_set_quantities(doc, {ids[sku]: free[sku] for sku in ids})
			known |= {sku: [ids.get(sku), free[sku]] for sku in part}
		values = {"last_error": None, "last_pushed": now_datetime()}
	except (requests.RequestException, frappe.ValidationError) as e:
		values = {"last_error": strip_html(str(e))[:500]}
	doc.db_set({**values, "pushed": json.dumps(known)})


def _ask(doc, query, variables):
	if not SHOP.fullmatch(doc.shop_domain or ""):
		frappe.throw(_("The shop domain must end in .myshopify.com."))
	r = requests.post(
		f"https://{doc.shop_domain}/admin/api/{doc.api_version}/graphql.json",
		headers={"X-Shopify-Access-Token": doc.get_password("access_token")},
		json={"query": query, "variables": variables},
		timeout=30,
	)
	r.raise_for_status()
	answer = r.json()
	if answer.get("errors"):
		frappe.throw(json.dumps(answer["errors"])[:400])
	return answer["data"]


def _find_ids(doc, skus):
	"""{sku: inventory item id} for the SKUs the shop has."""
	skus = [s for s in skus if '"' not in s and "\\" not in s]
	if not skus:
		return {}
	data = _ask(
		doc,
		"query($q: String!) { productVariants(first: 250, query: $q) { nodes { sku inventoryItem { id } } } }",
		{"q": " OR ".join(f'sku:"{s}"' for s in skus)},
	)
	wanted = set(skus)
	return {
		n["sku"]: n["inventoryItem"]["id"] for n in data["productVariants"]["nodes"] if n["sku"] in wanted
	}


def _set_quantities(doc, quantities):
	data = _ask(
		doc,
		"mutation($input: InventorySetQuantitiesInput!, $key: String!) { inventorySetQuantities(input: $input) "
		"@idempotent(key: $key) { userErrors { field message } } }",
		{
			"key": str(uuid.uuid4()),
			"input": {
				"name": "available",
				"reason": "correction",
				"quantities": [
					{
						"inventoryItemId": item,
						"locationId": f"gid://shopify/Location/{re.sub(r'[^0-9]', '', doc.location_id or '')}",
						"quantity": qty,
						"changeFromQuantity": None,  # ERPNext knows the stock; the shop's own figure does not count
					}
					for item, qty in quantities.items()
				],
			},
		},
	)
	if errors := data["inventorySetQuantities"]["userErrors"]:
		frappe.throw("; ".join(e["message"] for e in errors)[:400])
