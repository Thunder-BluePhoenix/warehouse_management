import frappe
from frappe.utils import add_days, nowdate

from warehouse_management.api import scan, wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestWave(WMTestCase):
	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		self.switch(1)

	def undo(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="wave")
		frappe.clear_cache()

	def switch(self, on, field="enable_wave_picking"):
		for name in frappe.get_all("WMS Settings", pluck="name"):
			frappe.db.set_value("WMS Settings", name, field, on)
			frappe.clear_document_cache("WMS Settings", name)

	def order(self, who, lines, warehouse, days=7):
		customer = f"_WV {who}"
		if not frappe.db.exists("Customer", customer):
			frappe.get_doc(
				doctype="Customer",
				customer_name=customer,
				customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}),
				territory=frappe.db.get_value("Territory", {"is_group": 0}),
			).insert()
		order = frappe.get_doc(
			doctype="Sales Order",
			customer=customer,
			company=self.company,
			transaction_date=nowdate(),
			delivery_date=add_days(nowdate(), days),
			items=[{"item_code": i, "qty": q, "rate": 100, "warehouse": warehouse} for i, q in lines],
		).insert()
		order.submit()
		return order.name

	def reasons(self, result):
		return {s["order"]: s["reason"] for s in result["skipped"]}

	def test_one_walk_then_a_box_per_customer(self):
		floor, _slot, (a, b) = self.floor_with_levels("_WV A")
		bolt, nut = self.item("_WV Bolt"), self.item("_WV Nut")
		self.receive(bolt, a.name, qty=10)
		self.receive(nut, b.name, qty=10)
		first = self.order("One", [(bolt, 3)], a.name)
		second = self.order("Two", [(bolt, 2), (nut, 4)], a.name)

		made = wave.create_wave([first, second], floor.name)
		self.assertEqual((set(made["orders"]), made["short"], made["skipped"]), ({first, second}, [], []))
		pick = made["pick_list"]
		self.assertFalse(frappe.db.get_value("Pick List", pick, "customer"))
		stops = {r["item_code"]: (r["qty"], r["orders"]) for r in scan.get_pick(pick)["rows"]}
		self.assertEqual(stops, {bolt: (5, 2), nut: (4, 1)})

		scan.record_pick(pick, bolt, qty=5, warehouse=a.name)  # one scan covers both orders
		scan.record_pick(pick, nut, qty=4, warehouse=b.name)
		self.assertTrue(all(r["picked"] == r["qty"] for r in scan.get_pick(pick)["rows"]))
		with self.assertRaises(frappe.ValidationError):
			wave.get_sort(pick)  # not finished yet
		done = scan.finish_pick(pick)
		self.assertTrue(done["sort"])
		self.assertEqual((len(done["delivery_notes"]), done["short"]), (2, []))

		box = {b["customer"]: b["box"] for b in wave.get_sort(pick)["boxes"]}
		self.assertEqual(set(box.values()), {1, 2})
		result = wave.sort_scan(pick, bolt, 6)
		self.assertEqual(
			{p["box"]: p["qty"] for p in result["placed"]}, {box["_WV One"]: 3, box["_WV Two"]: 2}
		)
		self.assertEqual(result["over"], 1)
		with self.assertRaises(frappe.ValidationError):
			wave.sort_scan(pick, bolt)  # every box has its bolts
		wave.sort_scan(pick, nut, 4)
		for b in wave.get_sort(pick)["boxes"]:
			self.assertTrue(b["open"] and all(r["in"] == r["qty"] for r in b["rows"]))
			scan.close_package(b["delivery_note"])
			frappe.get_doc("Delivery Note", b["delivery_note"]).submit()
		self.assertEqual({b["shipped"] for b in wave.get_sort(pick)["boxes"]}, {True})
		self.assertEqual(frappe.db.get_value("Sales Order", second, "per_delivered"), 100)

	def test_orders_that_cannot_be_picked_are_left_out(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_WV B")
		_f, _s, (elsewhere,) = self.floor_with_levels("_WV C", 1)
		part, other = self.item("_WV Part"), self.item("_WV Other")
		self.receive(part, a.name, qty=5)
		self.receive(part, elsewhere.name, qty=50)
		self.receive(other, elsewhere.name, qty=50)
		late = self.order("One", [(part, 4)], a.name, days=9)
		early = self.order("Two", [(part, 3)], a.name, days=2)
		away = self.order("Three", [(other, 1)], a.name)
		made = wave.create_wave([late, early, away, "nonsense"], floor.name)
		self.assertEqual(self.reasons(made), {away: "nothing in stock here", "nonsense": "not open"})
		planned = {
			r.sales_order: r.stock_qty for r in frappe.get_doc("Pick List", made["pick_list"]).locations
		}
		self.assertEqual(planned, {early: 3, late: 2})  # the earlier delivery date is served first
		self.assertEqual(made["short"], [late])
		# they are on an open pick now: a second wave would pick them twice
		with self.assertRaises(frappe.ValidationError) as error:
			wave.create_wave([late, early], floor.name)
		self.assertIn(made["pick_list"], str(error.exception))

	def test_serial_nos_go_to_the_box_that_ships_them(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_WV D")
		part = self.item("_WV Serial", has_serial_no=1)
		self.receive(part, a.name, qty=2, use_serial_batch_fields=1, serial_no="_WV-SN-1\n_WV-SN-2")
		orders = [self.order(who, [(part, 1)], a.name) for who in ("One", "Two")]
		pick = wave.create_wave(orders, floor.name)["pick_list"]
		for serial in ("_WV-SN-2", "_WV-SN-1"):
			scan.record_pick(pick, serial)
		scan.finish_pick(pick)
		with self.assertRaises(frappe.ValidationError):
			wave.sort_scan(pick, part)  # which one?
		box_of = {}
		for number, note in wave._boxes(pick):
			box_of[note.items[0].serial_no] = number
		self.assertEqual(set(box_of), {"_WV-SN-1", "_WV-SN-2"})
		for serial, number in box_of.items():
			self.assertEqual(wave.sort_scan(pick, serial)["placed"][0]["box"], number)

	def test_bundle_parts_are_picked_and_boxed(self):
		floor, _slot, (a, b) = self.floor_with_levels("_WV G")
		pump, seal = self.item("_WV Pump"), self.item("_WV Seal")
		kit = self.item("_WV Kit", is_stock_item=0)
		frappe.get_doc(
			doctype="Product Bundle",
			new_item_code=kit,
			items=[{"item_code": pump, "qty": 1}, {"item_code": seal, "qty": 2}],
		).insert()
		self.receive(pump, a.name, qty=10)
		self.receive(seal, b.name, qty=20)
		kits = self.order("One", [(kit, 3)], a.name)
		mixed = self.order("Two", [(kit, 1), (seal, 4)], a.name)
		pick = wave.create_wave([kits, mixed], floor.name)["pick_list"]
		stops = {r["item_code"]: r["qty"] for r in scan.get_pick(pick)["rows"]}
		self.assertEqual(stops, {pump: 4, seal: 12})
		scan.record_pick(pick, pump, qty=4, warehouse=a.name)
		scan.record_pick(pick, seal, qty=12, warehouse=b.name)
		done = scan.finish_pick(pick)
		self.assertEqual((done["short"], len(done["delivery_notes"])), ([], 2))

		box = {b["customer"]: b for b in wave.get_sort(pick)["boxes"]}
		rows = {(r["item_code"], r["qty"]) for r in box["_WV Two"]["rows"]}
		self.assertEqual(rows, {(pump, 1), (seal, 2), (seal, 4)})  # the parts, never the kit itself
		placed = {p["customer"]: p["qty"] for p in wave.sort_scan(pick, seal, 12)["placed"]}
		self.assertEqual(placed, {"_WV One": 6, "_WV Two": 6})
		self.assertEqual(wave.sort_scan(pick, pump, 5)["over"], 1)
		for b in wave.get_sort(pick)["boxes"]:
			self.assertTrue(all(r["in"] == r["qty"] for r in b["rows"]))
			scan.close_package(b["delivery_note"])
			frappe.get_doc("Delivery Note", b["delivery_note"]).submit()
		self.assertEqual(frappe.db.get_value("Sales Order", mixed, "per_delivered"), 100)

	def test_short_bundle_counts_whole_kits(self):
		floor, _slot, (a, b) = self.floor_with_levels("_WV H")
		pump, seal = self.item("_WV Pump 2"), self.item("_WV Seal 2")
		kit = self.item("_WV Kit 2", is_stock_item=0)
		parts = [{"item_code": pump, "qty": 1}, {"item_code": seal, "qty": 2}]
		frappe.get_doc(doctype="Product Bundle", new_item_code=kit, items=parts).insert()
		self.receive(pump, a.name, qty=10)
		self.receive(seal, b.name, qty=20)
		orders = [self.order("One", [(kit, 3)], a.name, days=2), self.order("Two", [(pump, 2)], a.name)]
		pick = wave.create_wave(orders, floor.name)["pick_list"]
		scan.record_pick(pick, pump, qty=5, warehouse=a.name)
		scan.record_pick(pick, seal, qty=5, warehouse=b.name)  # one short: only two whole kits
		(short,) = scan.finish_pick(pick)["short"]
		self.assertEqual((short["item_code"], short["picked"], short["missing"]), (kit, 2, 1))
		result = wave.sort_scan(pick, seal, 5)
		self.assertEqual((result["placed"][0]["qty"], result["over"]), (4, 1))  # the odd seal goes back
		result = wave.sort_scan(pick, pump, 5)
		self.assertEqual((sum(p["qty"] for p in result["placed"]), result["over"]), (4, 1))

	def test_pieces_go_into_a_line_sold_by_the_box(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_WV I")
		part = self.item("_WV Boxed", uoms=[{"uom": "Box", "conversion_factor": 12}])
		self.receive(part, a.name, qty=60)
		orders = [self.order(who, [(part, 1)], a.name) for who in ("One", "Two")]
		by_box = frappe.copy_doc(frappe.get_doc("Sales Order", orders[0]))
		by_box.items[0].update({"uom": "Box", "conversion_factor": 12, "qty": 2, "rate": 120})
		by_box.insert().submit()
		frappe.db.set_value("UOM", "Box", "must_be_whole_number", 1)
		frappe.clear_document_cache("UOM", "Box")
		pick = wave.create_wave([by_box.name, orders[1]], floor.name)["pick_list"]
		scan.record_pick(pick, part, qty=25)
		scan.finish_pick(pick)
		rows = {b["customer"]: b["rows"][0] for b in wave.get_sort(pick)["boxes"]}
		self.assertEqual(
			{c: (r["qty"], r["uom"]) for c, r in rows.items()},
			{"_WV One": (24, "Nos"), "_WV Two": (1, "Nos")},
		)
		with self.assertRaises(frappe.ValidationError) as error:
			wave.sort_scan(pick, part)  # one loose piece is not a box
		self.assertIn("Box of 12", str(error.exception))
		result = wave.sort_scan(pick, part, 25)
		self.assertEqual({p["customer"]: p["qty"] for p in result["placed"]}, {"_WV One": 24, "_WV Two": 1})
		self.assertEqual(result["over"], 0)
		for b in wave.get_sort(pick)["boxes"]:
			slip = scan.close_package(b["delivery_note"])["packing_slip"]
			if b["customer"] == "_WV One":
				line = frappe.get_doc("Packing Slip", slip).items[0]
				self.assertEqual((line.qty, line.stock_uom), (2, "Box"))

	def test_picks_from_the_picking_level_first(self):
		floor, _slot, (reserve, face) = self.floor_with_levels("_WV E")
		part = self.item("_WV Face")
		self.receive(part, reserve.name, qty=10)  # older: ERPNext would take this first
		self.receive(part, face.name, qty=3)
		frappe.get_doc(doctype="Refill Rule", item_code=part, warehouse=face.name, max_qty=5).insert()
		order = self.order("One", [(part, 4)], reserve.name)

		def planned():
			made = wave.create_wave([order], floor.name)["pick_list"]
			rows = {r.warehouse: r.stock_qty for r in frappe.get_doc("Pick List", made).locations}
			frappe.delete_doc("Pick List", made)
			return rows

		self.switch(1, "enable_replenishment")
		self.assertEqual(planned(), {face.name: 3, reserve.name: 1})
		self.switch(0, "enable_replenishment")
		self.assertEqual(planned(), {reserve.name: 4})

	def test_off_means_refused(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_WV F")
		part = self.item("_WV Off")
		self.receive(part, a.name, qty=5)
		orders = [self.order(who, [(part, 1)], a.name) for who in ("One", "Two")]
		pick = wave.create_wave(orders, floor.name)["pick_list"]
		self.switch(0)
		self.assertRaises(frappe.PermissionError, wave.create_wave, orders, floor.name)
		self.assertEqual(len(scan.get_pick(pick)["rows"]), 2)  # shown per order, as ERPNext lists them
		scan.record_pick(pick, part, qty=2)
		self.assertFalse(scan.finish_pick(pick)["sort"])
		self.assertRaises(frappe.PermissionError, wave.get_sort, pick)
		self.assertRaises(frappe.PermissionError, wave.sort_scan, pick, part)
