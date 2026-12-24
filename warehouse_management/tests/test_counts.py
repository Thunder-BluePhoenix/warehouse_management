import frappe
from frappe.utils import add_days, now_datetime

from warehouse_management.api import counts, insights, scan
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestCounts(WMTestCase):
	undo, switch = test_wave.TestWave.undo, test_wave.TestWave.switch
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for field in ("enable_count_suggestions", "enable_color_by", "enable_count_view"):
			self.switch(1, field)
		self.switch(90, "count_overdue_days")
		self.counter = self.user("ct-counter@example.com", "Stock User")
		self.boss = self.user("ct-boss@example.com", "Stock Manager")

	def count(self, location, qty, approve=True, days_ago=0):
		"""Count everything at `location` as `qty`."""
		frappe.set_user(self.counter)
		doc = frappe.get_doc(doctype="Cycle Count", company=self.company, location=location).insert()
		for r in doc.items:
			r.update({"counted": 1, "counted_qty": qty})
		doc.save()
		frappe.get_doc("Cycle Count", doc.name).send_for_approval()
		if approve:
			frappe.set_user(self.boss)
			frappe.get_doc("Cycle Count", doc.name).submit()
		frappe.set_user("Administrator")
		if days_ago:
			frappe.db.set_value(
				"Cycle Count",
				doc.name,
				"counted_at",
				add_days(now_datetime(), -days_ago),
				update_modified=False,
			)
		return doc.name

	def due(self, floor):
		return {r["location"]: r["reason"] for r in counts.suggest_counts(floor)["rows"]}

	def colors(self, floor):
		return {lv: c[0] for lv, c in insights.get_level_colors(floor, "Count Progress")["levels"].items()}

	def test_what_to_count_next(self):
		floor, _slot, levels = self.floor_with_levels("_CT A", levels=6)
		new, fresh, old, wrong, busy, _empty = (lv.name for lv in levels)
		part = self.item("_CT Part")
		for lv in (new, fresh, old, wrong, busy):
			self.receive(part, lv, qty=5)
		for _i in range(3):
			self.receive(part, busy, qty=1)
		self.count(fresh, 5, days_ago=40)
		self.count(old, 5, days_ago=95)
		self.count(wrong, 4, days_ago=40)
		self.count(busy, 8, days_ago=40)

		due = self.due(floor.name)
		self.assertEqual(list(due), [wrong, new, busy, old])  # fresh waits for its 90 days, empty has nothing
		self.assertIn("did not match", due[wrong])
		self.switch(2, "suggested_counts")
		out = counts.suggest_counts(floor.name)
		self.assertEqual((out["total"], len(out["rows"])), (4, 2))
		frappe.set_user(self.counter)  # the count is blind: they do not learn that it was wrong
		self.assertNotIn("match", self.due(floor.name)[wrong])

	def test_start(self):
		floor, _slot, (a, b) = self.floor_with_levels("_CT B")
		part = self.item("_CT Part")
		self.receive(part, a.name, qty=5)
		self.receive(part, b.name, qty=5)
		frappe.set_user(self.counter)
		name = counts.start_count(a.name)
		self.assertEqual([r["item_code"] for r in scan.get_count(name)["rows"]], [part])
		self.assertEqual(list(self.due(floor.name)), [b.name])
		with self.assertRaises(frappe.ValidationError):
			counts.start_count(a.name)
		with self.assertRaises(frappe.PermissionError):  # only levels
			counts.start_count(floor.name)
		frappe.set_user(self.user("ct-viewer@example.com", "Sales User"))
		with self.assertRaises(frappe.PermissionError):
			counts.start_count(b.name)
		frappe.set_user("Administrator")
		self.switch(0, "enable_count_suggestions")
		for call in (lambda: counts.suggest_counts(floor.name), lambda: counts.start_count(b.name)):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_the_map_follows_the_counting(self):
		floor, slot, levels = self.floor_with_levels("_CT C", levels=5)
		a, b, c, old, tote_level = (lv.name for lv in levels)
		part, nut = self.item("_CT Part"), self.item("_CT Nut")
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_CT-T1", company=self.company, location=tote_level
		).insert()
		for wh in (a, b, c, old, tote.warehouse):
			self.receive(part, wh, qty=5)
		self.receive(nut, a, qty=5)
		self.count(old, 5, days_ago=30)
		self.assertEqual(set(self.colors(floor.name).values()), {1})

		self.count(b, 5)
		self.count(c, 4, approve=False)
		self.assertEqual({lv: self.colors(floor.name)[lv] for lv in (a, b, c)}, {a: 1, b: 0, c: 3})
		frappe.set_user(self.counter)
		seen = insights.get_level_colors(floor.name, "Count Progress")
		self.assertEqual((seen["levels"][c][0], len(seen["legend"])), (0, 3))  # no word of the difference

		name = frappe.get_doc(doctype="Cycle Count", company=self.company, location=slot.name).insert().name
		scan.record_count(name, part, a, qty=5)
		scan.record_count(name, part, tote.warehouse, qty=5)
		levels = insights.get_level_colors(floor.name, "Count Progress")["levels"]
		self.assertEqual(levels[a], [2, "1 of 2 counted"])
		self.assertEqual((levels[tote_level][0], levels[b][0]), (0, 2))  # the newest count is what matters

		frappe.set_user("Administrator")
		self.switch(0, "enable_count_view")
		with self.assertRaises(frappe.PermissionError):
			self.colors(floor.name)

	def test_scan_to_see(self):
		self.switch(1, "enable_scan_to_see")
		self.switch("2D", "scan_to_see_view")
		floor, slot, (a, _b) = self.floor_with_levels("_CT D")
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_CT-T2", company=self.company, location=a.name
		).insert()
		serial = self.item("_CT Serial", has_serial_no=1)
		self.receive(serial, tote.warehouse, use_serial_batch_fields=1, serial_no="_CT-S1")
		place = {"floor": floor.name, "slot": slot.name, "level": a.name, "view": "2d"}
		for code in (a.name, tote.name, "_CT-S1"):
			self.assertEqual(scan.see(code), place, code)
		with self.assertRaises(frappe.ValidationError):
			scan.see(serial)
		self.switch(0, "enable_scan_to_see")
		with self.assertRaises(frappe.PermissionError):
			scan.see(a.name)
