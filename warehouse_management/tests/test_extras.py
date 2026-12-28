import frappe
from frappe.utils import add_days, now_datetime

from warehouse_management.api import audit, couriers, insights, move, returns, scan, yard
from warehouse_management.api import warehouse_3d as api
from warehouse_management.tests import test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class ExtrasCase(WMTestCase):
	"""Returns, courier labels, the audit trail with validation, and the vehicle yard. All off by default."""

	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)

	def ship(self, lines, submit=True):
		"""lines: [(item, qty, level, extra)]"""
		self.order("One", [(lines[0][0], 1)], lines[0][2])  # makes the customer
		note = frappe.get_doc(
			doctype="Delivery Note",
			customer="_WV One",
			company=self.company,
			items=[
				{"item_code": i, "qty": q, "rate": 100, "warehouse": w, **more} for i, q, w, more in lines
			],
		).insert()
		if submit:
			note.submit()
		return note

	def stock(self, item, warehouse):
		return frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0

	def person(self, email, *roles):
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				doctype="User",
				email=email,
				first_name=email,
				send_welcome_email=0,
				roles=[{"role": r} for r in roles],
			).insert(ignore_permissions=True)
		return email

	def seal(self):
		"""What the commit does."""
		for name in frappe.get_all(audit.ENTRY, {"seq": 0}, pluck="name", order_by="at, creation"):
			audit._seal(name)


class TestReturns(ExtrasCase):
	def test_goods_come_back_against_their_delivery(self):
		# ERPNext's default. Goods of two levels that go back to one must not count as an item typed twice.
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 0)
		_f, _s, (a, b, bad, c) = self.floor_with_levels("_EX R", 4)
		part = self.item("_EX Part")
		box = self.item("_EX Boxed", uoms=[{"uom": "Box", "conversion_factor": 6}])
		serial = self.item("_EX Serial", has_serial_no=1)
		self.receive(part, a.name, qty=10)
		self.receive(part, c.name, qty=10)
		self.receive(box, a.name, qty=12)
		self.receive(serial, a.name, qty=2, use_serial_batch_fields=1, serial_no="_EX-1\n_EX-2")
		own = {"use_serial_batch_fields": 1, "serial_no": "_EX-1"}
		note = self.ship(
			[
				(part, 2, a.name, {}),
				(part, 3, c.name, {}),
				(box, 2, a.name, {"uom": "Box", "conversion_factor": 6}),
				(serial, 1, a.name, own),
			]
		)
		with self.assertRaises(frappe.PermissionError):
			returns.find(note.name)
		self.switch(1, "enable_returns")
		self.switch(bad.name, "returns_damaged_level")

		self.assertEqual(returns.find("_EX-1")["name"], note.name)
		shipped = returns.find(note.name)
		self.assertEqual([r["left"] for r in shipped["rows"]], [2, 3, 12, 1])
		with self.assertRaises(frappe.ValidationError):
			returns.check("_EX-2", note.name)  # still here
		with self.assertRaises(frappe.ValidationError):
			returns.post(note.name, [{"item_code": part, "qty": 6, "target": b.name}])
		with self.assertRaises(frappe.ValidationError):
			returns.post(note.name, [{"item_code": serial, "qty": 1, "target": b.name}])

		back = returns.post(
			note.name,
			[
				{"item_code": part, "qty": 4, "target": b.name},  # over both rows of the delivery
				{"item_code": box, "qty": 1, "damaged": 1},  # one piece of a box
				{"item_code": serial, "qty": 1, "serial_no": "_EX-1", "target": b.name},
			],
			"Not wanted",
		)
		doc = frappe.get_doc("Delivery Note", back)
		self.assertEqual((doc.docstatus, doc.is_return, doc.return_against), (1, 1, note.name))
		self.assertEqual((self.stock(part, b.name), self.stock(box, bad.name)), (4, 1))
		self.assertEqual(frappe.db.get_value("Serial No", "_EX-1", "warehouse"), b.name)
		left = {}
		for r in returns.get_note(note.name)["rows"]:
			left[r["item_code"]] = left.get(r["item_code"], 0) + r["left"]
		self.assertEqual(left, {part: 1, box: 11, serial: 0})
		with self.assertRaises(frappe.ValidationError):
			returns.post(note.name, [{"item_code": part, "qty": 2, "target": b.name}])

	def test_a_label_per_box_until_the_courier_takes_it(self):
		_f, _s, (a, _b) = self.floor_with_levels("_EX C")
		part = self.item("_EX Part")
		self.receive(part, a.name, qty=10)
		note = self.ship([(part, 2, a.name, {})], submit=False)
		courier = frappe.get_doc(
			doctype="Courier", courier_name="_EX Fast", numbers="AB1001\nAB1002"
		).insert()
		with self.assertRaises(frappe.PermissionError):
			couriers.make_parcel(note.name, courier.name)
		self.switch(1, "enable_courier_labels")
		parcel = couriers.make_parcel(note.name, courier.name, cash=50)
		self.assertEqual(couriers.get_boxes(note.name)["boxes"][0]["parcel"].tracking_no, "AB1001")
		with self.assertRaises(frappe.ValidationError):
			couriers.make_parcel(note.name, courier.name)  # one label per box
		with self.assertRaises(frappe.ValidationError):
			couriers.hand_over(parcel)  # not shipped yet
		page = frappe.get_print("Courier Parcel", parcel, "WMS Courier Label")
		self.assertIn("AB1001", page)
		self.assertIn("<svg", page)

		couriers.cancel_parcel(parcel)
		parcel = couriers.make_parcel(note.name, courier.name)
		note.submit()
		self.assertEqual(couriers.find("AB1002"), {"kind": "parcel", "name": parcel})
		self.assertIn(parcel, [w.name for w in couriers.waiting(courier.name)])
		self.assertEqual(couriers.hand_over(parcel)["left"], 0)
		with self.assertRaises(frappe.ValidationError):
			couriers.hand_over(parcel)
		with self.assertRaises(frappe.ValidationError):
			couriers.next_number(courier.name)

	def test_the_barcode_is_code_128(self):
		# "A" in set B: start 104, A = 33, check (104 + 33) % 103 = 34, stop
		svg = str(couriers.wm_barcode_svg("A"))
		self.assertIn('viewBox="0 0 66 10"', svg)  # 11 + 11 + 11 + 13 bar widths and the white space
		self.assertEqual(svg.count("<rect"), 3 * 3 + 4)


class TestAudit(ExtrasCase):
	def last(self, **where):
		return frappe.get_all(audit.ENTRY, where, ["name", *audit.SEALED], order_by="creation desc", limit=1)[
			0
		]

	def test_the_trail_is_complete_or_says_what_is_not(self):
		_f, _s, (a, _b) = self.floor_with_levels("_EX A")
		part = self.item("_EX Part")
		before = frappe.db.count(audit.ENTRY)
		self.receive(part, a.name, qty=1)
		self.assertEqual(frappe.db.count(audit.ENTRY), before)  # off
		self.switch(1, "enable_audit_trail")
		entry = self.receive(part, a.name, qty=5)
		entry.cancel()
		a.reload()
		a.wt_max_weight_kg = 100
		a.save()
		self.assertEqual(frappe.db.count(audit.ENTRY), before + 3)
		mine = self.last(document=entry.name, action="Submitted")
		self.assertIn(part, mine.changes)
		self.assertIn("100", self.last(document=a.name).changes)
		rows = audit.entries(frappe._dict(document=entry.name))
		self.assertEqual({r.action for r in rows}, {"Submitted", "Cancelled"})

		doc = frappe.get_doc(audit.ENTRY, mine.name)
		doc.reason = "other"
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		with self.assertRaises(frappe.PermissionError):
			frappe.delete_doc(audit.ENTRY, mine.name, force=True)

		self.assertFalse(audit.verify()["ok"])  # not sealed yet
		self.seal()
		self.assertTrue(audit.verify()["ok"], audit.verify()["broken"])
		# behind the back of the app, in the database itself
		frappe.db.savepoint("tamper")
		frappe.db.set_value(audit.ENTRY, mine.name, "user", "somebody@example.com", update_modified=False)
		self.assertIn("changed", audit.verify()["broken"])
		frappe.db.rollback(save_point="tamper")
		for where in ({"name": mine.name}, {"name": self.last().name}):
			frappe.db.delete(audit.ENTRY, where)
			self.assertIn("missing", audit.verify()["broken"])
			frappe.db.rollback(save_point="tamper")

	def test_signatures(self):
		_f, _s, (a, b) = self.floor_with_levels("_EX S")
		part = self.item("_EX Part")
		self.switch(1, "enable_audit_trail")
		self.switch(1, "sign_cancel")
		user = self.person("wm-ex-sign@example.com", "Stock Manager", "Stock User")
		word = frappe.generate_hash(length=24)
		frappe.utils.password.update_password(user, word)
		entry = self.receive(part, a.name, qty=5)
		other = self.receive(part, a.name, qty=5)
		frappe.set_user(user)
		entry = frappe.get_doc("Stock Entry", entry.name)
		with self.assertRaises(frappe.ValidationError):
			entry.cancel()
		with self.assertRaises(frappe.ValidationError):
			audit.sign("Stock Entry", entry.name, "cancel", "wrong item", "not the password")
		with self.assertRaises(frappe.ValidationError):
			audit.sign("Stock Entry", entry.name, "cancel", " ", word)
		audit.sign("Stock Entry", entry.name, "cancel", "wrong item", word)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Stock Entry", other.name).cancel()  # signed for the other one
		entry.reload()
		entry.cancel()
		done = self.last(document=entry.name, action="Cancelled")
		self.assertEqual((done.user, done.signed, done.reason), (user, 1, "wrong item"))

		# only a System Manager switches it off
		settings = frappe.get_doc("WMS Settings", frappe.get_all("WMS Settings", pluck="name")[0])
		settings.enable_audit_trail = 0
		with self.assertRaises(frappe.PermissionError):
			settings.save()

		# a release from quarantine waits as a draft for its signature
		frappe.set_user("Administrator")
		self.switch(1, "enable_quarantine")
		self.switch(1, "sign_release")
		self.switch(1, "enable_map_moves")
		self.switch(0, "quarantine_needs_inspection")
		frappe.db.set_value("Warehouse", a.name, "is_rejected_warehouse", 1)
		made = move.move_item(part, a.name, b.name, 1)["stock_entry"]
		self.assertEqual(frappe.db.get_value("Stock Entry", made, "docstatus"), 0)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Stock Entry", made).submit()

	def test_a_validation_run(self):
		floor, _s, (a, _b) = self.floor_with_levels("_EX V")
		self.receive(self.item("_EX Part"), a.name, qty=5)
		self.switch(1, "enable_audit_trail")
		self.seal()
		run = frappe.get_doc(doctype="Validation Run", purpose="Test", warehouse=floor.name)
		with self.assertRaises(frappe.PermissionError):
			run.insert()
		self.switch(1, "enable_validation")
		entries = frappe.db.count(audit.ENTRY)
		run = frappe.get_doc(doctype="Validation Run", purpose="Test", warehouse=floor.name).insert()
		run.run_tests()
		self.assertEqual(frappe.db.count(audit.ENTRY), entries)  # the tests undid what they did
		self.assertEqual([r.idx for r in run.checks], list(range(1, len(run.checks) + 1)))
		found = {r.test: (r.result, r.found) for r in run.checks if r.kind == "Automatic"}
		for test in (
			"Compare the documents of the app with its files.",
			"Sign with a wrong password.",
			"Change an entry of the audit trail.",
			"Delete an entry of the audit trail.",
			"Go through the whole audit trail.",
			"Change a setting.",
			"Approve a count as the person who counted.",
		):
			self.assertEqual(found[test][0], "Passed", (test, found[test]))
		run.checks[0].result = "Failed" if run.checks[0].result == "Passed" else "Passed"
		with self.assertRaises(frappe.ValidationError):
			run.save()  # an automatic result is not typed
		run.reload()
		with self.assertRaises(frappe.ValidationError):
			run.submit()  # no signature
		run.reload()
		for r in run.checks:
			if r.kind == "By Hand":
				r.result = "Passed"
		run.conclusion = "The scheduler is off on a test site."
		run.save()
		word = frappe.generate_hash(length=24)
		user = self.person("wm-ex-quality@example.com", "Quality Manager", "Stock User")
		frappe.utils.password.update_password(user, word)
		frappe.set_user(user)
		audit.sign("Validation Run", run.name, "submit", "tested", word)
		run = frappe.get_doc("Validation Run", run.name)
		run.submit()
		self.assertIn(run.status, ("Passed", "Failed"))
		self.assertEqual(self.last(document=run.name).reason, "tested")


class TestYard(ExtrasCase):
	def test_a_vehicle_from_the_gate_to_its_bay(self):
		floor, _s, (a, b) = self.floor_with_levels("_EX Y")
		car = self.item("_EX Car", has_serial_no=1)
		self.receive(car, a.name, qty=1, use_serial_batch_fields=1, serial_no="_EX-VIN-1")
		with self.assertRaises(frappe.PermissionError):
			yard.get_vehicle("_EX-VIN-1")
		self.assertEqual(yard.badges([a.name], {a.name: ["_EX-VIN-1"]}), {})
		self.switch(1, "enable_vehicle_yard")
		self.switch("Arrived\nReady", "yard_statuses")
		self.switch(30, "yard_long_days")
		with self.assertRaises(frappe.ValidationError):
			yard.set_vehicle("_EX-VIN-1", {"status": "Flying"})
		yard.set_vehicle("_EX-VIN-1", {"status": "Ready", "registration_no": "mh 12-ex 0001"})
		self.assertEqual(yard.find("MH12 EX 0001")["serial_no"], "_EX-VIN-1")
		self.assertEqual(api.find_locations("mh12ex0001")[0]["warehouse"], a.name)

		frappe.db.sql(
			"UPDATE `tabSerial and Batch Bundle` b JOIN `tabSerial and Batch Entry` e ON e.parent = b.name "
			"SET b.creation = %s WHERE e.serial_no = '_EX-VIN-1'",
			add_days(now_datetime(), -40),
		)
		yard.move("_EX-VIN-1", b.name)
		vehicle = yard.get_vehicle("_EX-VIN-1")
		self.assertEqual((vehicle["bay"], vehicle["days"]), (b.name, 40))  # a move keeps the date
		self.assertEqual(
			[x["label"] for x in yard.badges([b.name], {b.name: ["_EX-VIN-1"]})[b.name]],
			["MH12EX0001", "Ready", "40 days"],
		)
		row = next(r for r in yard.vehicles(frappe._dict(company=self.company)) if r.serial_no == "_EX-VIN-1")
		self.assertEqual((row.status, row.days, row.bay), ("Ready", 40, b.name))

		self.switch(1, "enable_color_by")
		view = insights.get_level_colors(floor.name, "Vehicle Status")
		self.assertEqual(view["levels"], {b.name: [1, "Ready"]})
		self.assertEqual(scan.resolve("_EX-VIN-1")["kind"], "serial")

		gate = frappe.get_doc(
			doctype="Gate Entry",
			entry_type="In",
			company=self.company,
			item_code=car,
			serial_no="_EX-VIN-2",
			warehouse=a.name,
			basic_rate=10,
		).insert()
		gate.submit()
		self.assertEqual(yard.get_vehicle("_EX-VIN-2")["status"], "Arrived")
