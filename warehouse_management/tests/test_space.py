"""Best spots, booked levels, the tidy-up plan and the Free to Sell view."""

import frappe
from frappe.utils import add_to_date, now_datetime

from warehouse_management.api import insights, scan, space
from warehouse_management.api import warehouse_3d as api
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestSpace(WMTestCase):
	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for flag in ("best_spot", "bookings", "tidy_up", "color_by", "sellable_view"):
			self.switch(1, f"enable_{flag}")
		self.switch("Nearest", "best_spot_prefer")
		self.switch(None, "route_start")
		self.switch(24, "booking_hours")

	def spots(self, floor, item, qty=1):
		return [s["warehouse"] for s in space.get_best_spots(floor.name, item, qty)]

	def floor_of_ten(self, prefix, levels=3):
		floor, slot, made = self.floor_with_levels(prefix, levels)
		for lv in made:
			api.save_uom_capacity(lv.name, "Nos", 10)
		return floor, slot, [lv.name for lv in made]

	def test_best_spot(self):
		floor, _slot, (a, b, c) = self.floor_of_ten("_SP A")
		bolt = self.item("_SP Bolt")
		self.receive(bolt, a, qty=8)
		self.receive(bolt, c, qty=2)
		self.assertEqual(self.spots(floor, bolt), [a, b, c])
		self.assertEqual(self.spots(floor, bolt, 5), [b, c])  # no room on the first
		self.switch("Emptiest", "best_spot_prefer")
		self.assertEqual(self.spots(floor, bolt), [b, c, a])
		self.switch("Same Item", "best_spot_prefer")
		self.assertEqual(self.spots(floor, bolt), [a, c, b])
		self.switch(1, "best_spot_count")
		self.assertEqual(self.spots(floor, bolt), [a])
		self.switch(0, "enable_best_spot")
		self.assertRaises(frappe.PermissionError, space.get_best_spots, floor.name, bolt)

	def test_booking_keeps_a_level_free(self):
		floor, _slot, (a, b, _c) = self.floor_of_ten("_SP B")
		bolt, nut = self.item("_SP Bolt"), self.item("_SP Nut")
		worker = self.user("sp-worker@example.com", "Stock User")
		frappe.set_user(worker)
		(name,) = space.book(a, "Truck 12", item_code=nut)
		self.assertRaises(frappe.ValidationError, space.book, a, "Somebody else")
		self.assertRaises(frappe.ValidationError, space.book, floor.name, "Not a level")
		frappe.set_user("Administrator")
		(row,) = space.get_bookings(floor.name)
		self.assertEqual((row["location"], row["booked_for"]), (a, "Truck 12"))
		self.assertNotIn(a, self.spots(floor, bolt))
		self.assertEqual(self.spots(floor, nut)[0], a)  # its own goods go there first
		self.assertEqual(api.suggest_free_bay(floor.name, bolt)["warehouse"], b)
		self.assertEqual(scan.suggest_putaway(nut)["code"], a)

		frappe.clear_messages()
		self.receive(bolt, a)  # said, not refused
		self.assertTrue(any("Truck 12" in str(m) for m in frappe.get_message_log()))
		frappe.db.set_value("Level Booking", name, "until", add_to_date(now_datetime(), hours=-1))
		self.assertEqual(space.get_bookings(floor.name), [])  # it ends by itself
		(again,) = space.book(b, "Truck 13")
		space.end_booking(again, arrived=1)
		self.assertEqual(space.get_bookings(floor.name), [])
		self.switch(0, "enable_bookings")
		self.assertRaises(frappe.PermissionError, space.book, b, "Off")

	def test_tidy_plan_empties_levels(self):
		floor, _slot, (a, b, c) = self.floor_of_ten("_SP C")
		bolt, nut = self.item("_SP Bolt"), self.item("_SP Nut")
		self.receive(bolt, a, qty=2)
		self.receive(nut, b, qty=6)
		self.receive(bolt, c, qty=3)
		plan = space.get_tidy_plan(floor.name)
		# to its own kind, although the other level is fuller
		self.assertEqual([(m["source"], m["target"], m["qty"]) for m in plan["moves"]], [(a, c, 2)])
		self.assertEqual(len(plan["freed"]), 1)
		self.order("Tidy", [(bolt, 1)], a)  # part of it is promised now: that level stays, the other one goes
		moves = space.get_tidy_plan(floor.name)["moves"]
		self.assertNotIn(a, {m["source"] for m in moves})
		self.switch(10, "tidy_half_full")
		self.assertEqual(space.get_tidy_plan(floor.name)["moves"], [])

	def test_free_to_sell(self):
		floor, _slot, (a, b, c) = self.floor_of_ten("_SP D")
		bolt, nut = self.item("_SP Bolt"), self.item("_SP Nut")
		self.receive(bolt, a, qty=5)
		self.receive(nut, b, qty=5)
		self.receive(nut, c, qty=5)
		self.order("Sell", [(bolt, 5)], a)
		self.order("Sell", [(nut, 2)], b)
		frappe.get_doc(doctype="Stock Hold", item_code=nut, warehouse=c, qty=5).insert()
		self.switch(1, "sellable_counts_holds")

		def view():
			return {
				k: v[0] for k, v in insights.get_level_colors(floor.name, "Free to Sell")["levels"].items()
			}

		self.assertEqual(view(), {a: 2, b: 1, c: 2})
		self.switch(0, "sellable_counts_holds")
		self.assertEqual(view(), {a: 2, b: 1, c: 0})
