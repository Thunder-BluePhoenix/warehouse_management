import base64
import hashlib
import hmac
import json
import time
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_to_date, flt, now_datetime, nowdate

from warehouse_management.api import devices, history, insights, losses, refill, shop, wall, warehouse_3d
from warehouse_management.tests.test_wm_features import WMTestCase


class TestShop(WMTestCase):
	"""A shop with two shelves that sells from one warehouse, and a warehouse in another building that fills it."""

	def setUp(self):
		frappe.db.savepoint("shop")
		self.addCleanup(self.undo)
		frappe.db.set_value("Refill Rule", {"disabled": 0}, "disabled", 1)
		_f, _s, (self.back, self.other) = self.floor_with_levels("_SH Back")
		self.ws = frappe.get_doc(
			doctype="WMS Settings",
			settings_name="_SH Shop",
			enable_color_by=1,
			enable_replenishment=1,
			enable_shelf_stock=1,
			enable_shelf_gaps=1,
			enable_size_grid=1,
			enable_live_sales=1,
			enable_sales_view=1,
			enable_wall_screen=1,
			refill_from=frappe.db.get_value("Warehouse", self.back.parent_warehouse, "parent_warehouse"),
		).insert()
		self.floor, self.slot, (self.a, self.b) = self.floor_with_levels("_SH Shop")
		self.till = self.wh("_SH Till Stock", None, is_group=0)
		self.floor.update({"custom_wms_settings": self.ws.name, "wt_sells_from": self.till.name})
		self.floor.save()
		self.shirt = self.item("_SH Shirt")

	def undo(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="shop")
		frappe.clear_cache()

	def rule(self, level, low, high, order=0, item=None):
		return frappe.get_doc(
			doctype="Refill Rule",
			item_code=item or self.shirt,
			warehouse=level.name,
			min_qty=low,
			max_qty=high,
			sell_order=order,
		).insert()

	def switch(self, **values):
		self.ws.reload()
		self.ws.update(values)
		self.ws.save()

	def sell(self, qty, item=None, **more):
		customer = frappe.db.get_value("Customer", {"disabled": 0}) or frappe.get_doc(
			doctype="Customer", customer_name="_SH Customer"
		).insert(ignore_mandatory=True)
		return self.voucher(customer if isinstance(customer, str) else customer.name, item, qty, **more)

	def voucher(self, customer, item, qty, tags=None, barcode=None, days=0):
		"""What a till leaves behind. Accounts and taxes differ per site and do not matter here, so the invoice is written
		straight to its tables and its stock goes out with a Material Issue."""
		invoice = frappe.get_doc(
			doctype="Sales Invoice",
			company=self.company,
			customer=customer,
			docstatus=1,
			update_stock=1,
			posting_date=add_days(nowdate(), -days),
			wt_shelf_tags=tags,
			posting_time=now_datetime().time(),
		)
		invoice.append(
			"items",
			{
				"item_code": item or self.shirt,
				"item_name": item or self.shirt,
				"warehouse": self.till.name,
				"stock_qty": qty,
				"barcode": barcode,
				"stock_uom": "Nos",
				"base_net_amount": qty * 100,
			},
		)
		invoice.set_new_name()
		for row in invoice.items:
			row.update({"parent": invoice.name, "docstatus": 1, "name": frappe.generate_hash(length=10)})
			row.db_insert()
		invoice.db_insert()
		self.issue(item or self.shirt, qty)
		return invoice

	def issue(self, item, qty):
		frappe.get_doc(
			doctype="Stock Entry",
			stock_entry_type="Material Issue",
			company=self.company,
			items=[{"item_code": item, "qty": qty, "s_warehouse": self.till.name}],
		).insert().submit()

	def shelves(self, item=None):
		at = {r.warehouse: r.qty for r in shop.work_out({item or self.shirt})}
		return at.get(self.a.name), at.get(self.b.name)

	def test_sales_come_off_the_shelves(self):
		self.rule(self.a, 2, 10, order=1)
		self.rule(self.b, 2, 10, order=2)
		self.receive(self.shirt, self.till.name, qty=15)
		self.assertEqual(self.shelves(), (10, 5))  # never checked: as planned, the first one full
		shop.check_shelf(self.a.name, {self.shirt: 6})
		shop.check_shelf(self.b.name, {self.shirt: 4})
		self.assertEqual(self.shelves(), (6, 4))
		self.sell(8)
		self.assertEqual(self.shelves(), (0, 2))  # the first shelf is empty, then the second
		self.receive(self.shirt, self.till.name, qty=20)  # to the shop floor, not to a shelf
		self.assertEqual(self.shelves(), (0, 2))
		self.sell(1)
		self.assertEqual(self.shelves(), (0, 1))

		self.assertEqual(shop.check_shelf(self.a.name, {self.shirt: 3})["too_many"], [])
		self.assertEqual(self.shelves(), (3, 1))
		more = shop.check_shelf(self.a.name, {self.shirt: 500})["too_many"]
		self.assertEqual([(m["item_code"], m["book"]) for m in more], [(self.shirt, 26)])
		self.assertEqual(frappe.db.get_value("Bin", {"warehouse": self.till.name}, "actual_qty"), 26)

	def test_filled_from_the_warehouse(self):
		self.rule(self.a, 2, 10)
		self.receive(self.shirt, self.till.name, qty=1)
		self.receive(self.shirt, self.back.name, qty=30)
		self.assertEqual(
			[(m["source"], m["target"], m["qty"], m["have"]) for m in refill.get_refills()["moves"]],
			[(self.back.name, self.a.name, 9, 1)],
		)
		with self.assertRaises(frappe.ValidationError):
			refill.refill(self.shirt, self.back.name, self.a.name, 10)  # above the maximum
		refill.refill(self.shirt, self.back.name, self.a.name, 9)
		self.assertEqual(self.shelves()[0], 10)
		stock = dict(
			frappe.get_all("Bin", {"item_code": self.shirt}, ["warehouse", "actual_qty"], as_list=True)
		)
		self.assertEqual((stock[self.till.name], stock[self.back.name]), (10, 21))
		self.assertFalse(stock.get(self.a.name))  # the shelf's own warehouse holds nothing
		self.sell(9)
		self.assertEqual(self.shelves()[0], 1)

		self.switch(refill_from=None)  # only its own building now, which has none
		self.assertEqual(refill.get_refills()["moves"], [])
		with self.assertRaises(frappe.ValidationError):
			refill.refill(self.shirt, self.back.name, self.a.name, 1)

	def test_map_search_and_views(self):
		self.rule(self.a, 2, 10)
		self.receive(self.shirt, self.till.name, qty=5)
		self.receive(self.shirt, self.back.name, qty=30)
		(slot,) = warehouse_3d.get_slots(self.floor.name)
		level = next(lv for lv in slot["levels"] if lv["wh"] == self.a.name)
		self.assertEqual([(u["qty"], u["cap"]) for u in level["uoms"]], [(5, 10)])
		self.assertEqual([(i["c"], i["a"]) for i in level["items"]], [(self.shirt, 5)])
		self.assertEqual(level["shelf"]["unchecked"], 1)
		self.assertEqual([i["a"] for i in warehouse_3d.get_level_items(self.a.name)], [5])
		hits = {h["warehouse"] for h in warehouse_3d.find_locations(self.shirt)}
		self.assertEqual(hits, {self.a.name, self.back.name})  # the shelf, not the till's warehouse

		before = str(add_to_date(now_datetime(), seconds=-2))
		self.sell(5)
		live = shop.get_live(self.floor.name, before)
		self.assertEqual((live["count"], live["moves"][0]["levels"]), (5, [self.a.name]))
		self.assertIn("500", live["amount"])
		self.assertEqual(shop.get_live(self.floor.name, live["now"])["moves"], [])
		self.assertEqual(wall.get_wall(self.floor.name, before)["sales"]["count"], 5)

		sales = insights.get_level_colors(self.floor.name, "Sales")["levels"]
		self.assertEqual(
			(sales[self.a.name][0], sales[self.b.name][0] if self.b.name in sales else 0), (4, 0)
		)
		gaps = shop.get_gaps(self.floor.name)
		self.assertEqual([(r["warehouse"], r["bad"]) for r in gaps["rows"]], [(self.a.name, True)])
		self.assertIn("30", gaps["rows"][0]["text"])
		self.assertEqual(gaps["levels"][self.a.name][0], 3)
		colours = insights.get_level_colors(self.floor.name, "Missing from Shelves")["levels"]
		self.assertEqual(colours[self.a.name][0], 3)

	def test_search_adds_up_to_the_stock(self):
		"""The search box: every piece ERPNext counts is in one of the places, and what is free is really free."""

		def found(query=self.shirt):
			(it,) = warehouse_3d.search(query)["items"]
			book = frappe.get_all("Bin", {"item_code": self.shirt}, pluck="actual_qty")
			self.assertEqual(it["total"], sum(book))
			self.assertEqual(sum(p["qty"] for p in it["places"]), it["total"])
			return it["free"], [(p["warehouse"], p["qty"], p["part"]) for p in it["places"]]

		self.switch(enable_loss_watch=1)
		self.rule(self.a, 2, 10)
		self.receive(self.shirt, self.till.name, qty=25)
		self.receive(self.shirt, self.back.name, qty=30)
		back, shelf, till = self.back.name, self.a.name, self.till.name
		self.assertEqual(found(), (55, [(back, 30, None), (shelf, 10, None), (till, 15, "loose")]))
		hits = warehouse_3d.find_locations(self.shirt)  # WhatsApp and WMS Scan add these up
		self.assertEqual(sum(h["qty"] for h in hits if h["kind"] == "Item"), 55)

		# three were not found on the shelf: ERPNext still has them, nobody can sell them
		shop.check_shelf(shelf, {self.shirt: 10})  # the first check has nothing to compare with
		shop.check_shelf(shelf, {self.shirt: 7})
		self.assertEqual(
			found(), (52, [(back, 30, None), (shelf, 7, None), (till, 15, "loose"), (till, 3, "missing")])
		)
		(row,) = [r for r in losses.get_losses(self.floor.name)["rows"] if "do" in r]
		entry = losses.write_off(**row["do"]["args"])["link"].rsplit("/", 1)[-1]
		self.assertEqual(found()[0], 52)  # a draft changes no stock
		frappe.get_doc("Stock Entry", entry).submit()
		self.assertEqual(found(), (52, [(back, 30, None), (shelf, 7, None), (till, 15, "loose")]))

		frappe.db.set_value("Bin", {"item_code": self.shirt, "warehouse": back}, "reserved_qty", 12)
		self.assertEqual(found()[0], 40)
		frappe.db.set_value("Warehouse", back, "is_rejected_warehouse", 1)
		self.assertEqual(found(), (10, [(shelf, 7, None), (back, 30, "rejected"), (till, 15, "loose")]))

		# its story has the shop's own warehouse too, though that has no settings of its own
		self.switch(enable_item_history=1)
		story = history.get_history(self.shirt)
		self.assertEqual(story["in_stock"], 52)
		self.assertIn(till, [n["warehouse"] for n in story["now"]])
		self.assertIn(till, [e["to"].get("warehouse") for e in story["events"] if e["to"]])
		self.switch(enable_item_history=0, enable_loss_watch=0)

		# by barcode; and the item that was typed is there, however many others contain its code
		doc = frappe.get_doc("Item", self.shirt)
		doc.append("barcodes", {"barcode": "SH-BAR-1"})
		doc.save()
		self.assertEqual(warehouse_3d.search("SH-BAR-1")["items"][0]["code"], self.shirt)
		for n in range(3):
			self.item(f"_SH Shirt {n}")
		with patch.object(warehouse_3d, "MOST_ITEMS", 2):
			some = warehouse_3d.search(self.shirt)
		self.assertEqual((some["items"][0]["code"], len(some["items"]), some["more"]), (self.shirt, 2, True))
		(empty,) = warehouse_3d.search("_SH Shirt 2")["items"]
		self.assertEqual((empty["total"], empty["free"], empty["places"]), (0, 0, []))

	def test_size_grid(self):
		for name, values in {"_SH Size": ("S", "M", "L"), "_SH Colour": ("Blue", "Red")}.items():
			frappe.get_doc(
				doctype="Item Attribute",
				attribute_name=name,
				item_attribute_values=[{"attribute_value": v, "abbr": v} for v in values],
			).insert()
		self.switch(size_attribute="_SH Size")
		self.item(
			"_SH Tee", has_variants=1, attributes=[{"attribute": a} for a in ("_SH Size", "_SH Colour")]
		)
		for size, colour, shelf, behind in (("M", "Blue", 0, 6), ("S", "Blue", 3, 0), ("L", "Red", 2, 1)):
			code = f"_SH Tee {size} {colour}"
			self.item(
				code,
				variant_of="_SH Tee",
				attributes=[
					{"attribute": "_SH Size", "attribute_value": size},
					{"attribute": "_SH Colour", "attribute_value": colour},
				],
			)
			self.rule(self.a, 0, 5, item=code)
			for level, qty in ((self.till, shelf), (self.back, behind)):
				if qty:
					self.receive(code, level.name, qty=qty)
		(row,) = shop.get_sizes(self.floor.name)["rows"]
		self.assertEqual((row["grid"]["cols"], row["missing"]), (["S", "M", "L"], 1))
		lines = {ln["label"]: ln["cells"] for ln in row["grid"]["lines"]}
		self.assertEqual((lines["Blue"]["M"]["shelf"], lines["Blue"]["M"]["behind"]), (0, 6))
		self.assertEqual((lines["Red"]["L"]["shelf"], lines["Red"]["L"]["behind"]), (2, 1))

	def test_off_or_not_allowed(self):
		self.rule(self.a, 2, 10)
		self.receive(self.shirt, self.till.name, qty=5)
		for flag, call in (
			("enable_live_sales", shop.get_live),
			("enable_shelf_gaps", shop.get_gaps),
			("enable_size_grid", shop.get_sizes),
		):
			self.switch(**{flag: 0})
			with self.assertRaises(frappe.PermissionError):
				call(self.floor.name)
		self.switch(enable_shelf_stock=0, enable_live_sales=1)
		with self.assertRaises(frappe.ValidationError):
			shop.get_shelf(self.a.name)
		self.assertEqual(shop.work_out({self.shirt}), [])
		(slot,) = warehouse_3d.get_slots(self.floor.name)
		self.assertFalse(any(lv["uoms"] for lv in slot["levels"]))
		self.assertNotIn("Sales", insights.views_for(self.ws.reload() or self.ws))

		self.switch(enable_shelf_stock=1)
		self.assertEqual([s["warehouse"] for s in shop.suggest_checks(self.floor.name)], [self.a.name])
		for bad in ({}, {"_SH Other": 1}, {self.shirt: -1}, {self.shirt: "x"}):
			with self.assertRaises(frappe.ValidationError):
				shop.check_shelf(self.a.name, bad)
		user = frappe.get_doc(
			doctype="User", email="sh@example.com", first_name="SH", send_welcome_email=0
		).insert()
		frappe.set_user(user.name)
		for call in (
			lambda: shop.get_live(self.floor.name),
			lambda: shop.get_gaps(self.floor.name),
			lambda: shop.suggest_checks(),
			lambda: shop.check_shelf(self.a.name, {self.shirt: 1}),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_till_warehouse_must_hold_stock(self):
		self.floor.wt_sells_from = self.root
		with self.assertRaises(frappe.ValidationError):
			self.floor.save()

	def two_shelves(self, a, b, **settings):
		"""The shirt on both shelves, just checked, with what the till's warehouse has."""
		self.switch(**settings)
		rules = self.rule(self.a, 1, 50, order=1), self.rule(self.b, 1, 50, order=2)
		self.receive(self.shirt, self.till.name, qty=a + b)
		for level, qty in ((self.a, a), (self.b, b)):
			shop.check_shelf(level.name, {self.shirt: qty})
		return rules

	def test_tag_names_the_shelf(self):
		_first, second = self.two_shelves(10, 10)
		with self.assertRaises(frappe.PermissionError):
			losses.make_tag(second.name)
		self.switch(enable_shelf_tags=1)
		tag = losses.make_tag(second.name)
		self.assertEqual(losses.make_tag(second.name), tag)
		from erpnext.stock.utils import scan_barcode

		self.assertEqual(scan_barcode(tag)["item_code"], self.shirt)
		before = str(add_to_date(now_datetime(), seconds=-2))
		self.sell(3, tags=json.dumps({tag: 3}))  # as the till writes it down
		self.assertEqual(self.shelves(), (10, 7))
		self.assertEqual(shop.get_live(self.floor.name, before)["moves"][0]["levels"], [self.b.name])
		self.sell(2, barcode=tag)  # as an invoice form does
		self.sell(4, tags=json.dumps({tag: 1}))  # one with the tag, three without: from the first shelf
		self.sell(1, tags='{"SH-NOBODYS": 5, "x": "y"}')
		self.sell(1, tags="[not json")
		self.assertEqual(self.shelves(), (5, 4))
		sales = insights.get_level_colors(self.floor.name, "Sales")["levels"]
		self.assertIn("6 ", sales[self.b.name][1])
		self.switch(enable_shelf_tags=0)
		self.assertEqual(self.shelves(), (0, 9))  # off means off

	def test_learns_which_shelf_sells(self):
		rules = self.two_shelves(20, 20, learn_shelves=1)
		self.sell(12)
		self.assertEqual(self.shelves(), (8, 20))  # nothing learned yet
		shop.check_shelf(self.a.name, {self.shirt: 17})
		shop.check_shelf(self.b.name, {self.shirt: 11})
		self.assertEqual([flt(r.db_get("taken_qty")) for r in rules], [3, 9])
		self.sell(8)
		self.assertEqual(self.shelves(), (15, 5))
		self.sell(9)  # more than the second shelf's share can give: the rest is on the first
		self.assertEqual(self.shelves(), (11, 0))
		self.assertEqual(sum(self.shelves()), 11)
		self.switch(learn_shelves=0)
		self.assertEqual(self.shelves(), (0, 11))

	def test_missing_is_kept_and_written_off(self):
		self.two_shelves(10, 10)
		self.assertEqual(shop.check_shelf(self.a.name, {self.shirt: 9})["short"], [])  # off: nothing kept
		self.switch(enable_loss_watch=1)
		found = shop.check_shelf(self.a.name, {self.shirt: 5})
		self.assertEqual([s["missing"] for s in found["short"]], [4])
		self.assertEqual(
			shop.check_shelf(self.b.name, {self.shirt: 11})["short"], []
		)  # one only stood elsewhere
		losses.set_reason(found["short"][0]["name"], "Stolen")
		with self.assertRaises(frappe.ValidationError):
			losses.set_reason(found["short"][0]["name"], "Ghosts")
		panel = losses.get_losses(self.floor.name)
		(row,) = panel["rows"]
		self.assertTrue(row["text"].startswith("3 missing"), row["text"])
		self.assertIn("Stolen", row["text"])
		self.assertGreater(panel["levels"][self.a.name][0], 0)
		self.assertEqual(panel["levels"][self.b.name][0], 0)
		colours = insights.get_level_colors(self.floor.name, "Losses")["levels"]
		self.assertGreater(colours[self.a.name][0], 0)
		self.assertEqual({c["why"] for c in shop.suggest_checks(self.floor.name)}, {None})  # checked today
		frappe.db.set_value("Refill Rule", {"warehouse": self.a.name}, "checked_at", add_days(nowdate(), -3))
		first = shop.suggest_checks(self.floor.name)[0]
		self.assertEqual((first["warehouse"], bool(first["why"])), (self.a.name, True))

		self.assertEqual(self.shelves(), (5, 11))
		done = losses.write_off(**row["do"]["args"])
		entry = frappe.get_last_doc("Stock Entry", {"purpose": "Material Issue", "docstatus": 0})
		self.assertIn(entry.name, done["message"])
		self.assertEqual([(i.qty, i.s_warehouse) for i in entry.items], [(3, self.till.name)])
		with self.assertRaises(frappe.ValidationError):
			losses.write_off(**row["do"]["args"])  # once
		entry.submit()
		self.assertEqual(self.shelves(), (5, 11))  # what was written off is no sale
		self.sell(2)
		self.assertEqual(self.shelves(), (3, 11))
		entry.reload()
		entry.cancel()
		self.assertEqual(self.shelves(), (3, 11))
		self.assertIn("do", losses.get_losses(self.floor.name)["rows"][0])

		user = frappe.get_doc(
			doctype="User",
			email="sh@example.com",
			first_name="SH",
			send_welcome_email=0,
			roles=[{"role": "Stock User"}],
		).insert()
		frappe.set_user(user.name)
		with self.assertRaises(frappe.PermissionError):
			losses.write_off(**row["do"]["args"])
		with self.assertRaises(frappe.PermissionError):
			losses.set_reason(found["short"][0]["name"], "Broken")
		self.assertNotIn("do", losses.get_losses(self.floor.name)["rows"][0])

	def test_stopped_selling(self):
		self.switch(enable_loss_watch=1)
		other = self.item("_SH Socks")
		self.rule(self.a, 1, 50)
		self.rule(self.b, 1, 50, item=other)
		for item in (self.shirt, other):
			self.receive(item, self.till.name, qty=40)
		for ago in range(14, 0, -1):
			self.sell(1, item=other, days=ago)
			if ago > 6:
				self.sell(1, days=ago)
		(row,) = losses.get_losses(self.floor.name)["rows"]
		self.assertEqual((row["warehouse"], row["bad"]), (self.a.name, 1))
		for lost in ({}, {self.shirt: -2}):  # also when something was lost there before
			for item, difference in lost.items():
				frappe.get_doc(
					doctype="Shelf Check", item_code=item, warehouse=self.a.name, till_warehouse=self.till.name, difference=difference
				).insert()  # fmt: skip
				frappe.db.set_value(
					"Refill Rule", {"warehouse": self.a.name}, "checked_at", add_days(nowdate(), -20)
				)
			first = shop.suggest_checks(self.floor.name)[0]
			self.assertEqual(first["warehouse"], self.a.name)
			self.assertIn("stopped selling", first["why"])
		shop.check_shelf(self.a.name, {self.shirt: 30})  # somebody looked
		self.assertEqual([r for r in losses.get_losses(self.floor.name)["rows"] if r.get("bad")], [])
		self.switch(enable_loss_watch=0)
		self.assertRaises(frappe.PermissionError, losses.get_losses, self.floor.name)

	def test_devices(self):
		self.two_shelves(10, 10, enable_loss_watch=1, enable_problem_pins=1)
		secret = frappe.generate_hash()

		def device(name, kind, location):
			return frappe.get_doc(
				doctype="Shelf Device", device_name=name, kind=kind, location=location, enabled=1,
				secret=secret, acts_as="Administrator",
			).insert()  # fmt: skip

		device("_SH Scale", "Shelf Sensor", self.a.name)
		device("_SH Gate", "Exit Gate", self.floor.name)
		clock = [int(time.time())]

		def send(name, message, key=secret, at=None):
			clock[0] += 1
			body = json.dumps({"time": at or clock[0], **message}).encode()
			signed = base64.b64encode(hmac.new(key.encode(), body, hashlib.sha256).digest()).decode()
			request = frappe._dict(
				headers={"X-WMS-Device": name, "X-WMS-Hmac-Sha256": signed},
				get_data=lambda: body,
				content_length=len(body),
			)
			jobs = []
			with (
				patch.object(frappe.local, "request", request, create=True),
				patch.object(
					devices.frappe, "enqueue", lambda f, name, message, **kw: jobs.append((f, name, message))
				),
			):
				status = devices.report().status_code
			for f, *args in jobs:
				f(*args)
			return status

		counts = {"counts": {self.shirt: 7}}
		self.assertEqual(send("_SH Scale", counts), 404)  # not ticked
		self.switch(enable_shelf_devices=1)
		self.assertEqual(send("_SH Scale", counts, key="wrong"), 401)
		self.assertEqual(send("_SH Nobody", counts), 401)
		self.assertEqual(send("_SH Scale", counts, at=int(time.time()) - 3600), 409)
		self.assertEqual(send("_SH Scale", counts), 200)
		self.assertEqual(self.shelves(), (7, 10))
		self.assertEqual(send("_SH Scale", {"counts": {self.shirt: 1}}, at=clock[0]), 409)  # sent again
		check = frappe.get_last_doc("Shelf Check")
		self.assertEqual((check.difference, check.device), (-3, "_SH Scale"))
		send("_SH Scale", {"counts": {"_SH Unknown": 1}})
		self.assertIn("Refused", frappe.db.get_value("Shelf Device", "_SH Scale", "last_message"))

		watch = self.item("_SH Watch", has_serial_no=1)
		for serial, warehouse in (("_SH-IN", self.till.name), ("_SH-SOLD", None)):
			doc = frappe.new_doc("Serial No")
			doc.update({"name": serial, "serial_no": serial, "item_code": watch, "warehouse": warehouse})
			doc.db_insert()
		for _again in range(2):
			self.assertEqual(send("_SH Gate", {"serials": ["_SH-IN", "_SH-SOLD", "_SH-WHAT"]}), 200)
		(alarm,) = frappe.get_all(
			"Warehouse Problem", {"location": self.floor.name}, ["description", "item_code"]
		)
		self.assertIn("_SH-IN", alarm.description)

	def test_any_kind_of_shop(self):
		self.assertTrue(frappe.db.exists("Place Type", "Pharmacy"))
		frappe.get_doc(
			doctype="Place Type", type_name="_SH Bicycle Shop", default_fixture="Floor Display"
		).insert()
		self.switch(store_type="_SH Bicycle Shop", enable_shop_look=1)
		self.assertEqual(warehouse_3d._profile(self.ws)["shop"]["fixture"], "Floor Display")
