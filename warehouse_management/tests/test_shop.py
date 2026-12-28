import frappe
from frappe.utils import add_to_date, now_datetime, nowdate

from warehouse_management.api import insights, refill, shop, wall, warehouse_3d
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

	def sell(self, qty, item=None):
		customer = frappe.db.get_value("Customer", {"disabled": 0}) or frappe.get_doc(
			doctype="Customer", customer_name="_SH Customer"
		).insert(ignore_mandatory=True)
		return self.voucher(customer if isinstance(customer, str) else customer.name, item, qty)

	def voucher(self, customer, item, qty):
		"""What a till leaves behind. Accounts and taxes differ per site and do not matter here, so the invoice is written
		straight to its tables and its stock goes out with a Material Issue."""
		invoice = frappe.get_doc(
			doctype="Sales Invoice",
			company=self.company,
			customer=customer,
			docstatus=1,
			update_stock=1,
			posting_date=nowdate(),
			posting_time=now_datetime().time(),
		)
		invoice.append(
			"items",
			{
				"item_code": item or self.shirt,
				"item_name": item or self.shirt,
				"warehouse": self.till.name,
				"stock_qty": qty,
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
