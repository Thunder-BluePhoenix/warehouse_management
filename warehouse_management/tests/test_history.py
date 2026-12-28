import frappe

from warehouse_management.api import history, scan, wave
from warehouse_management.tests import test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestHistory(WMTestCase):
	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		self.switch(1)
		self.switch(1, "enable_item_history")

	def story(self, code, **kw):
		"""Oldest first: (what, from, to, qty)"""
		side = lambda p: p and ("hidden" if p.get("hidden") else p["tote"] or p["label"])  # noqa: E731
		events = history.get_history(code, **kw)["events"]
		return [(e["what"], side(e["from"]), side(e["to"]), e["qty"]) for e in reversed(events)]

	def move(self, item, source, target, qty=1, **row):
		line = {"item_code": item, "target": target, "qty": qty, **row}
		return scan.post_transfer(source, [line], "test")

	def user(self, email, *roles):
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				doctype="User",
				email=email,
				first_name=email,
				send_welcome_email=0,
				roles=[{"role": r} for r in roles],
			).insert(ignore_permissions=True)
		return email

	def test_the_story_beside_the_map(self):
		floor, slot, (a, b) = self.floor_with_levels("_HI M")
		part = self.item("_HI Map Part")
		self.receive(part, a.name, qty=5)
		self.move(part, a.name, b.name, qty=2)
		d = history.get_story(floor.name, part)
		self.assertIn("Now in stock: 5 Nos", d["note"])
		last = d["rows"][0]
		self.assertEqual((last["warehouse"], last["floor"], last["slot"]), (b.name, floor.name, slot.name))
		self.assertTrue(all(r["link"] and r["text"] for r in d["rows"]))
		short = history.get_story(floor.name, part, limit=1)["rows"]
		self.assertEqual(short[-1].get("args"), {"code": part, "limit": 2})
		self.assertEqual(history.get_story(floor.name)["rows"], [])
		self.switch(0, "enable_item_history")
		self.assertRaises(frappe.PermissionError, history.get_story, floor.name, part)

	def test_a_serial_no_from_receipt_to_customer(self):
		floor, _slot, (a, b) = self.floor_with_levels("_HI A")
		part = self.item("_HI Serial", has_serial_no=1)
		self.receive(part, a.name, qty=2, use_serial_batch_fields=1, serial_no="_HI-1\n_HI-10")
		self.move(part, a.name, b.name, serial_no="_HI-1")
		order = self.order("One", [(part, 1)], b.name)
		pick = wave.create_wave([order], floor.name)["pick_list"]
		pick_doc = frappe.get_doc("Pick List", pick)
		pick_doc.locations[0].update({"serial_no": "_HI-1", "warehouse": b.name})
		pick_doc.pick_manually = 1
		pick_doc.save()
		scan.record_pick(pick, "_HI-1")
		note = frappe.get_doc("Delivery Note", scan.finish_pick(pick)["delivery_notes"][0])
		before = history.get_history("_HI-1")["events"][0]
		note.submit()
		a, b = "_HI A L0", "_HI A L1"
		self.assertEqual(
			self.story("_HI-1"),
			[("Received", None, a, 1), ("Moved", a, b, 1), ("Picked", b, None, 1), ("Shipped", b, None, 1)],
		)
		self.assertEqual(self.story("_HI-10"), [("Received", None, a, 1)])  # not mixed up with _HI-1
		full = history.get_history("_HI-1")
		self.assertEqual((full["now"], full["events"][0]["party"]), ([], "_WV One"))
		self.assertEqual(before["at"], full["events"][1]["at"])  # shipping does not change when it was picked

	def test_an_item_that_travels_in_a_tote(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_HI B")
		part = self.item("_HI Part")
		self.receive(part, a.name, qty=10)
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_HI-T1", company=self.company, location=a.name
		).insert()
		scan.move_tote(tote.name, b.name)  # still empty: not part of the story
		scan.move_tote(tote.name, a.name)
		self.move(part, a.name, tote.name, 4)
		scan.move_tote(tote.name, b.name)
		a, b = "_HI B L0", "_HI B L1"
		self.assertEqual(
			self.story(part),
			[
				("Received", None, a, 10),
				("Moved", a, "_HI-T1", 4),
				("Moved with tote _HI-T1", a, b, 4),
			],
		)
		result = history.get_history(part)
		self.assertEqual(result["events"][1]["to"]["label"], a)  # where the tote stood at that time
		self.assertEqual(
			{(n["tote"], n["label"], n["qty"]) for n in result["now"]}, {(None, a, 6), ("_HI-T1", b, 4)}
		)

	def test_counts_corrections_and_batches(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_HI C")
		part, dated = self.item("_HI Count"), self.item("_HI Batch", has_batch_no=1)
		frappe.get_doc(doctype="Batch", batch_id="_HI-B1", item=dated).insert()
		frappe.get_doc(doctype="Batch", batch_id="_HI-B2", item=dated).insert()
		self.receive(part, a.name, qty=10)
		for batch, qty in (("_HI-B1", 5), ("_HI-B2", 7)):
			self.receive(dated, a.name, qty=qty, use_serial_batch_fields=1, batch_no=batch)
		self.move(dated, a.name, b.name, 2, batch_no="_HI-B1")
		self.assertEqual(
			self.story("_HI-B1"),
			[("Received", None, "_HI C L0", 5), ("Moved", "_HI C L0", "_HI C L1", 2)],
		)
		self.assertEqual({n["qty"] for n in history.get_history("_HI-B1")["now"]}, {3, 2})

		count = frappe.get_doc(doctype="Cycle Count", company=self.company, location=a.name).insert()
		scan.record_count(count.name, part, a.name, 8)
		self.assertNotIn("Counted", [e[0] for e in self.story(part)])  # not approved yet
		count.reload()
		count.mark_uncounted_as_zero()
		count.send_for_approval()
		frappe.set_user(self.user("_hi.boss@example.com", "Stock Manager", "Stock User"))
		frappe.get_doc("Cycle Count", count.name).submit()
		frappe.set_user("Administrator")
		self.assertEqual(
			sorted(self.story(part)[1:]),
			[("Counted", None, "_HI C L0", 8), ("Stock set to 8", None, "_HI C L0", None)],
		)

	def test_a_correction_of_serial_nos(self):
		_floor, _slot, (a, _b) = self.floor_with_levels("_HI F")
		part = self.item("_HI Corrected", has_serial_no=1)
		self.receive(part, a.name, qty=2, use_serial_batch_fields=1, serial_no="_HI-K\n_HI-L")
		frappe.get_doc(
			doctype="Stock Reconciliation",
			company=self.company,
			purpose="Stock Reconciliation",
			items=[
				{
					"item_code": part,
					"warehouse": a.name,
					"qty": 2,
					"valuation_rate": 10,
					"use_serial_batch_fields": 1,
					"serial_no": "_HI-K\n_HI-N",
				}
			],
		).insert().submit()
		self.assertEqual(self.story("_HI-K")[-1][0], "Confirmed")
		self.assertEqual(self.story("_HI-L")[-1][0], "Taken off by a stock correction")
		self.assertEqual([e[0] for e in self.story("_HI-N")], ["Added by a stock correction"])

	def test_who_sees_what(self):
		_floor, _slot, (mine, theirs) = self.floor_with_levels("_HI D")
		part = self.item("_HI Private")
		self.receive(part, theirs.name, qty=9)
		self.receive(part, mine.name, qty=5)
		self.move(part, mine.name, theirs.name, 2)
		worker = self.user("_hi.worker@example.com", "Stock User")
		frappe.get_doc(
			doctype="User Permission", user=worker, allow="Warehouse", for_value=mine.name
		).insert()
		self.assertTrue(all(e["who"] for e in history.get_history(part)["events"]))
		frappe.set_user(worker)
		self.assertEqual(
			self.story(part), [("Received", None, "_HI D L0", 5), ("Moved", "_HI D L0", "hidden", 2)]
		)
		result = history.get_history(part)
		self.assertNotIn(theirs.name, frappe.as_json(result))
		self.assertEqual(
			([n["qty"] for n in result["now"]], {e["who"] for e in result["events"]}), ([3], {None})
		)
		frappe.set_user("Administrator")
		for name in frappe.get_all("WMS Settings", pluck="name"):
			settings = frappe.get_doc("WMS Settings", name)
			settings.append("history_roles", {"role": "Stock User"})
			settings.save()
		frappe.set_user(worker)
		self.assertTrue(all(e["who"] for e in history.get_history(part)["events"]))

	def test_long_stories_come_in_parts_and_off_means_refused(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_HI E")
		part = self.item("_HI Busy")
		self.receive(part, a.name, qty=10)
		for _i in range(3):
			self.move(part, a.name, b.name, 1)
			self.move(part, b.name, a.name, 1)
		whole = self.story(part)
		self.assertEqual(len(whole), 7)
		for limit in range(1, 8):
			part_story = self.story(part, limit=limit)
			self.assertEqual(part_story, whole[-len(part_story) :])  # the newest ones, without holes
			self.assertEqual(len(part_story), limit)
			self.assertEqual(history.get_history(part, limit=limit)["more"], limit < 7)
		# opening stock on many shelves has one time, and must not come out empty
		opening = self.item("_HI Opening")
		row = {"item_code": opening, "t_warehouse": a.name, "qty": 1, "basic_rate": 10}
		frappe.get_doc(
			doctype="Stock Entry",
			stock_entry_type="Material Receipt",
			company=self.company,
			items=[dict(row) for _i in range(12)],
		).insert().submit()
		first = history.get_history(opening, limit=2)
		self.assertEqual((len(first["events"]), first["more"]), (8, True))
		rest = history.get_history(opening, limit=first["limit"] * 2)
		self.assertEqual((len(rest["events"]), rest["more"]), (12, False))
		with self.assertRaises(frappe.ValidationError):
			history.get_history(a.name)  # a place has no story of its own
		self.switch(0, "enable_item_history")
		self.assertRaises(frappe.PermissionError, history.get_history, part)
