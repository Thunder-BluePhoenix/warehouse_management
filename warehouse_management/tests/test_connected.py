"""Scans that arrive late, questions on WhatsApp, and sales channels. Nothing here talks to an outside service."""

import base64
import hashlib
import hmac
import json
from unittest.mock import patch

import frappe
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from warehouse_management.api import channels, offline, scan, whatsapp
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class Answer:
	ok, text = True, ""

	def __init__(self, data=None):
		self.data = data

	def json(self):
		return self.data

	def raise_for_status(self):
		pass


class TestConnected(WMTestCase):
	undo, switch = test_wave.TestWave.undo, test_wave.TestWave.switch
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for flag in ("offline_scan", "whatsapp", "channels"):
			self.switch(1, f"enable_{flag}")

	def ask(self, method, body=b"", headers=None, **kw):
		"""Call a webhook the way the web server does. Background jobs run at once."""
		before = getattr(frappe.local, "request", None)
		frappe.local.request = Request(
			EnvironBuilder(method=kw.pop("http", "POST"), data=body, headers=headers, **kw).get_environ()
		)
		jobs = []
		try:
			with patch.object(frappe, "enqueue", lambda fn, **a: jobs.append((fn, a))):
				status = method().status_code
		finally:
			frappe.local.request = before
		for fn, a in jobs:
			fn(**{k: v for k, v in a.items() if k not in ("queue", "enqueue_after_commit")})
		return status, len(jobs)

	# ── offline ──────────────────────────────────────────

	def test_offline_scans_are_done_once(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_CO S")
		nut = self.item("_CO Nut")
		self.receive(nut, a.name, qty=10)
		pack = offline.get_pack()
		self.assertIn(a.name, pack["levels"])
		self.assertIn(nut, pack["items"])

		def job(key, qty, target=b.name):
			line = {"item_code": nut, "qty": qty, "target": target}
			return {"id": key * 16, "task": "putaway", "args": {"source_warehouse": a.name, "lines": [line]}}

		def on_b():
			return frappe.db.get_value("Bin", {"item_code": nut, "warehouse": b.name}, "actual_qty") or 0

		done = offline.sync([job("a", 4), job("b", 100), job("c", 1)])
		self.assertEqual(
			[done[k * 16]["done"] for k in "abc"], [True, False, True]
		)  # one failure stops nothing
		self.assertTrue(done["b" * 16]["error"])
		self.assertEqual(on_b(), 5)
		self.assertTrue(offline.sync([job("a", 4)])["a" * 16]["done"])  # the answer got lost: sent again
		self.assertEqual(on_b(), 5)
		self.receive(nut, a.name, qty=100)
		self.assertTrue(offline.sync([job("b", 100)])["b" * 16]["done"])  # a failed one can be tried again
		self.assertEqual(on_b(), 105)

		self.assertRaises(
			frappe.ValidationError, offline.sync, [{"id": "x" * 16, "task": "delete", "args": {}}]
		)
		frappe.set_user(self.user("co-other@example.com", "Stock User"))
		self.assertRaises(frappe.PermissionError, offline.sync, [job("a", 4)])
		frappe.set_user("Administrator")
		self.switch(0, "enable_offline_scan")
		self.assertFalse(offline.sync([job("d", 1)])["d" * 16]["done"])
		self.assertRaises(frappe.PermissionError, offline.get_pack)

	def test_a_scanned_batch_names_its_expiry(self):
		if not frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item"):
			self.skipTest("batches are off on this site")
		milk = self.item("_CO Milk", has_batch_no=1, has_expiry_date=1)
		frappe.get_doc(doctype="Batch", item=milk, batch_id="_CO-B1", expiry_date="2030-01-31").insert()
		self.assertEqual(str(scan.resolve("_CO-B1")["expiry_date"]), "2030-01-31")

	# ── WhatsApp ─────────────────────────────────────────

	def test_whatsapp(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_CO W")
		nut = self.item("_CO Bolt")
		self.receive(nut, a.name, qty=5)
		self.receive(nut, b.name, qty=7)
		settings = frappe.get_doc("WMS Settings", {"is_default": 1})
		settings.update(
			{
				"whatsapp_phone_id": "123",
				"whatsapp_token": "t",
				"whatsapp_app_secret": "s",
				"whatsapp_verify_token": "v",
				"whatsapp_people": [
					{"phone": "+91 98765 43210", "user": self.user("co-ask@example.com", "Stock User")},
					{"phone": "+91 11111 11111", "user": self.user("co-none@example.com", "Projects User")},
				],
			}
		)
		settings.save()

		def message(sender, text, mid):
			m = {"from": sender, "id": mid, "type": "text", "text": {"body": text}}
			return json.dumps({"entry": [{"changes": [{"value": {"messages": [m]}}]}]}).encode()

		def signed(body, secret=b"s"):
			return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()}

		sent = []
		with patch.object(whatsapp.requests, "post", lambda url, **kw: sent.append(kw["json"]) or Answer()):
			body = message("919876543210", "Where is _CO Bolt?", frappe.generate_hash())
			self.assertEqual(self.ask(whatsapp.webhook, body, signed(body, b"x")), (403, 0))
			self.assertEqual(self.ask(whatsapp.webhook, body), (403, 0))
			self.assertEqual(self.ask(whatsapp.webhook, body, signed(body)), (200, 1))
			frappe.set_user("Administrator")
			self.assertEqual(self.ask(whatsapp.webhook, body, signed(body)), (200, 0))  # Meta sent it twice
			text = sent[0]["text"]["body"]
			self.assertIn("12", text)
			self.assertIn(a.name, text)
			self.assertIn(b.name, text)
			body = message("15550001", "Where is _CO Bolt?", frappe.generate_hash())
			self.assertEqual(self.ask(whatsapp.webhook, body, signed(body)), (200, 0))  # nobody we know
			body = message("911111111111", "Where is _CO Bolt?", frappe.generate_hash())
			self.ask(whatsapp.webhook, body, signed(body))
			frappe.set_user("Administrator")
			self.assertNotIn(a.name, sent[1]["text"]["body"])  # their role may not see stock

		check = {"hub.mode": "subscribe", "hub.verify_token": "v", "hub.challenge": "42"}
		self.assertEqual(self.ask(whatsapp.webhook, http="GET", query_string=check)[0], 200)
		check["hub.verify_token"] = "w"
		self.assertEqual(self.ask(whatsapp.webhook, http="GET", query_string=check)[0], 403)
		self.switch(0, "enable_whatsapp")
		self.assertEqual(self.ask(whatsapp.webhook, body, signed(body))[0], 404)

	# ── sales channels ───────────────────────────────────

	def channel(self, level, **kw):
		return frappe.get_doc(
			{
				"doctype": "Sales Channel",
				"channel_name": "_CO Shop",
				"channel_type": "Shopify",
				"enabled": 1,
				"company": self.company,
				"shop_domain": "co-test.myshopify.com",
				"secret": "s",
				"customer": frappe.db.get_value("Customer", {"disabled": 0}),
				"order_user": "Administrator",
				"submit_orders": 1,
				"order_warehouse": level,
				"warehouse": level,
				"push_stock": 1,
				"access_token": "t",
				"location_id": "77",
				**kw,
			}
		).insert()

	def test_nobody_borrows_the_rights_of_another(self):
		_floor, _slot, (a, _b) = self.floor_with_levels("_CO G")
		settings = frappe.db.get_value("WMS Settings", {"is_default": 1})
		boss = self.user("co-boss@example.com", "Stock Manager")
		frappe.set_user(boss)
		doc = frappe.get_doc("WMS Settings", settings)
		doc.idle_days = 77
		doc.save()  # the rest of the settings stays theirs to change
		doc.append("whatsapp_people", {"phone": "+91 22222 22222", "user": "Administrator"})
		self.assertRaises(frappe.PermissionError, doc.save)
		doc = frappe.get_doc("WMS Settings", settings)
		doc.whatsapp_token = "mine"
		self.assertRaises(frappe.PermissionError, doc.save)
		self.assertRaises(frappe.PermissionError, self.channel, a.name)  # as Administrator
		self.channel(a.name, order_user=boss)

	def order(self, number, sku, topic="orders/create", secret=b"s", qty=3):
		body = json.dumps(
			{
				"id": number,
				"name": f"#{number}",
				"email": "buyer@example.com",
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"line_items": [
					{
						"sku": sku,
						"quantity": qty,
						"price": "50.00",
						"discount_allocations": [{"amount": "15.00"}],
					}
				],
			}
		).encode()
		sign = base64.b64encode(hmac.new(secret, body, hashlib.sha256).digest()).decode()
		return self.ask(
			channels.webhook,
			body,
			{
				"X-Shopify-Shop-Domain": "co-test.myshopify.com",
				"X-Shopify-Topic": topic,
				"X-Shopify-Hmac-Sha256": sign,
			},
		)

	def test_orders_from_a_shop(self):
		_floor, _slot, (a, _b) = self.floor_with_levels("_CO C")
		nut = self.item("_CO Shop Nut")
		self.receive(nut, a.name, qty=10)
		self.channel(a.name)

		def got(number):
			return frappe.get_doc("Channel Order", f"_CO Shop:{number}")

		self.assertEqual(self.order(1, nut, secret=b"x"), (401, 0))
		self.assertEqual(self.order(1, nut), (200, 1))
		self.assertEqual(self.order(1, nut), (200, 0))  # sent twice
		self.assertEqual((got(1).status, got(1).error), ("Done", None))
		self.assertNotIn("buyer@", got(1).details)
		sale = frappe.get_doc("Sales Order", got(1).sales_order)
		self.assertEqual(
			(sale.docstatus, sale.po_no, sale.items[0].qty, sale.items[0].rate), (1, "#1", 3, 45)
		)
		self.assertEqual(channels.free_stock(a.name)[nut], 7)
		self.order(1, nut, "orders/cancelled")
		self.assertEqual(got(1).status, "Cancelled")
		self.assertEqual(frappe.db.get_value("Sales Order", sale.name, "docstatus"), 2)
		self.assertEqual(channels.free_stock(a.name)[nut], 10)
		self.order(2, "NO-SUCH-SKU")
		self.assertEqual(got(2).status, "Failed")
		self.assertIn("NO-SUCH-SKU", got(2).error)
		self.switch(0, "enable_channels")
		self.assertEqual(self.order(3, nut)[0], 404)
		self.assertRaises(frappe.PermissionError, channels.get_stock, "_CO Shop")

	def test_free_stock_is_sent_where_it_changed(self):
		_floor, _slot, (a, _b) = self.floor_with_levels("_CO P")
		nut, bolt = self.item("_CO Push Nut"), self.item("_CO Push Bolt")
		self.receive(nut, a.name, qty=10)
		self.receive(bolt, a.name, qty=4)
		name = self.channel(a.name).name
		calls = []

		def post(url, json, **kw):
			self.assertTrue(url.startswith("https://co-test.myshopify.com/admin/api/"))
			calls.append(json["variables"])
			if "q" in json["variables"]:  # the shop sells the nut only
				nodes = [{"sku": nut, "inventoryItem": {"id": "gid://shopify/InventoryItem/5"}}]
				return Answer({"data": {"productVariants": {"nodes": nodes}}})
			return Answer({"data": {"inventorySetQuantities": {"userErrors": []}}})

		def sent():
			lines = [q for c in calls if "input" in c for q in c["input"]["quantities"]]
			calls.clear()
			return [(q["inventoryItemId"][-1], q["quantity"], q["locationId"]) for q in lines]

		with patch.object(channels.requests, "post", post):
			channels.push_stock(name)
			self.assertEqual(frappe.db.get_value("Sales Channel", name, "last_error"), None)
			self.assertEqual(sent(), [("5", 10, "gid://shopify/Location/77")])
			channels.push_stock(name)
			self.assertEqual(calls, [])  # nothing changed
			self.receive(nut, a.name, qty=2)
			channels.push_stock(name)
			self.assertEqual(sent(), [("5", 12, "gid://shopify/Location/77")])
			self.switch(0, "enable_channels")
			self.receive(nut, a.name, qty=2)
			channels.push_stock(name)
			self.assertEqual(calls, [])
		self.assertRaises(
			frappe.ValidationError,
			self.channel,
			a.name,
			channel_name="_CO Bad",
			shop_domain="evil.example.com",
		)
