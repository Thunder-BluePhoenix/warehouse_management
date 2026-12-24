"""Replay, layout trials, floor drawings, dock appointments, box sizes and the loading plan."""

import frappe
from frappe.utils import add_days, add_to_date, get_datetime, nowdate

from warehouse_management.api import docks, fit, replay, scan, truck
from warehouse_management.api import warehouse_3d as api
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestTrucks(WMTestCase):
	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for flag in (
			"replay",
			"layout_trial",
			"floor_plan",
			"dock_appointments",
			"fit_check",
			"loading_plan",
		):
			self.switch(1, f"enable_{flag}")
		self.switch(None, "trial_role")
		self.switch(90, "replay_days")
		self.switch(0, "fit_spare_percent")
		self.switch("Dock 1\nDock 2", "docks")

	def sized(self, code, *cm, **kw):
		item = self.item(code, **kw)
		frappe.db.set_value(
			"Item", item, dict(zip(("wt_item_length", "wt_item_width", "wt_item_height"), cm, strict=True))
		)
		return item

	def test_replay(self):
		floor, _slot, (a, b) = self.floor_with_levels("_TR R")
		bolt = self.item("_TR Bolt")
		for days, qty in ((20, 10), (5, 3)):
			entry = self.receive(bolt, a.name, qty=qty, submit=False)
			entry.update({"set_posting_time": 1, "posting_date": add_days(nowdate(), -days)})
			entry.save()
			entry.submit()
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_TR-T1", bin_type="Tote", company=self.company, location=a.name
		).insert()
		frappe.db.set_value(
			"Storage Bin Movement", {"storage_bin": tote.name}, "creation", add_days(nowdate(), -30)
		)
		tote.reload()
		entry = self.receive(bolt, tote.warehouse, qty=7, submit=False)
		entry.update({"set_posting_time": 1, "posting_date": add_days(nowdate(), -20)})
		entry.save()
		entry.submit()
		scan.move_tote(tote.name, b.name)  # today

		def day(back):
			return {lv: text for lv, (_i, text) in replay.get_day(floor.name, back)["levels"].items()}

		self.assertEqual(day(25), {})
		self.assertEqual(day(10), {a.name: f"17 x {bolt}"})  # the tote stood on the first level then
		self.assertEqual(day(0), {a.name: f"13 x {bolt}", b.name: f"7 x {bolt}"})
		self.switch(7, "replay_days")
		self.assertEqual(day(25), day(7))  # not further back than allowed
		self.switch(0, "enable_replay")
		self.assertRaises(frappe.PermissionError, replay.get_day, floor.name)

	def test_layout_trial(self):
		floor, _slot, levels = self.floor_with_levels("_TR L", 3)
		for lv in levels:
			api.save_uom_capacity(lv.name, "Nos", 40)
		trial = frappe.get_doc(doctype="Layout Trial", title="Taller", floor=floor.name).insert()
		self.assertEqual([(r.bays, r.tiers, r.capacity, r.uom) for r in trial.racks], [(1, 3, 40, "Nos")])
		both = trial.compare()
		self.assertEqual(both["today"], both["trial"])
		trial.racks[0].update({"bays": 4, "tiers": 5})
		both = trial.compare()
		self.assertEqual((both["today"]["capacity"], both["trial"]["capacity"]), ({"Nos": 120}, {"Nos": 800}))
		self.assertAlmostEqual(both["trial"]["area"], 4 * 1.5 * (1.2 + 3))
		trial.aisle = 2
		both = trial.compare()
		self.assertAlmostEqual(both["trial"]["area"], 4 * 1.5 * (1.2 + 2))
		self.assertAlmostEqual(both["today"]["area"], 1.5 * (1.2 + 3))
		self.switch("Accounts User", "trial_role")
		frappe.set_user(self.user("tr-manager@example.com", "Stock Manager"))
		again = frappe.get_doc(doctype="Layout Trial", title="No", floor=floor.name)
		self.assertRaises(frappe.PermissionError, again.insert)

	def test_floor_drawing(self):
		floor, _slot, _levels = self.floor_with_levels("_TR P")
		self.assertEqual(api.get_plans(floor.name), {})
		frappe.db.set_value("Warehouse", floor.name, {"wt_plan": "/files/hall.png", "wt_plan_width": 30})
		self.assertEqual(api.get_plans(floor.parent_warehouse)[floor.name].width, 30)
		self.switch(0, "enable_floor_plan")
		self.assertEqual(api.get_plans(floor.name), {})

	def test_docks(self):
		floor, _slot, (level, _b) = self.floor_with_levels("_TR D")
		starts = get_datetime(f"{add_days(nowdate(), 1)} 09:00:00")

		def book(dock, at, **kw):
			return frappe.get_doc(
				doctype="Dock Appointment", warehouse=floor.name, dock=dock, starts=at, minutes=60, **kw
			).insert()

		first = book("Dock 1", starts, vehicle_no="MH-12")
		self.assertRaises(frappe.ValidationError, book, "Dock 1", add_to_date(starts, minutes=30))
		self.assertRaises(frappe.ValidationError, book, "Dock 9", starts)
		book("Dock 2", starts)
		book("Dock 1", add_to_date(starts, minutes=60))  # right after it
		self.assertEqual(len(docks.get_appointments(level.name)["rows"]), 3)
		gate = frappe.get_doc(
			doctype="Gate Entry",
			entry_type="In",
			company=self.company,
			item_code=self.item("_TR Bolt"),
			qty=1,
			basic_rate=5,
			warehouse=level.name,
			dock_appointment=first.name,
		).insert()
		gate.submit()
		self.assertEqual(frappe.db.get_value("Dock Appointment", first.name, "status"), "Arrived")
		gate.cancel()
		self.assertEqual(frappe.db.get_value("Dock Appointment", first.name, "status"), "Booked")
		self.switch(0, "enable_dock_appointments")
		self.assertRaises(frappe.PermissionError, book, "Dock 2", add_to_date(starts, hours=5))

	def test_will_it_fit(self):
		self.assertEqual(fit.boxes_in([1.0, 1.0, 1.0], [0.5, 0.5, 0.5]), 8)
		self.assertEqual(fit.boxes_in([1.0, 0.4, 1.0], [0.4, 1.0, 0.5]), 2)  # turned
		self.assertEqual(fit.boxes_in([1.0, 1.0, 1.0], [1.2, 0.1, 0.1]), 0)  # too long, whatever the volume
		floor, _slot, (a, b) = self.floor_with_levels("_TR F", wt_length=1, wt_breadth=1, wt_height=1)
		crate = self.sized("_TR Crate", 50, 50, 50)
		self.assertTrue(fit.get_fit(floor.name, item_code=crate, qty=16)["fits"])
		late = fit.get_fit(floor.name, item_code=crate, qty=17)
		self.assertFalse(late["fits"])
		self.assertIn("1 of 17", late["note"])
		self.receive(crate, a.name, qty=4)
		self.assertEqual(
			[(r["warehouse"], r["text"]) for r in fit.get_fit(floor.name, item_code=crate, qty=10)["rows"]],
			[(b.name, f"8 x {crate}"), (a.name, f"2 x {crate}")],
		)
		self.switch(50, "fit_spare_percent")
		self.assertFalse(fit.get_fit(floor.name, item_code=crate, qty=7)["fits"])  # 4 and 2
		self.assertTrue(fit.get_fit(floor.name, item_code=crate, qty=6)["fits"])
		heavy = self.sized("_TR Lead", 10, 10, 10, weight_per_unit=100, weight_uom="Kg")
		frappe.db.set_value("Warehouse", {"name": ["in", [a.name, b.name]]}, "wt_max_weight_kg", 250)
		self.assertTrue(fit.get_fit(floor.name, item_code=heavy, qty=4)["fits"])  # two on each
		self.assertFalse(fit.get_fit(floor.name, item_code=heavy, qty=5)["fits"])

	def test_loading_plan(self):
		_floor, _slot, (a, _b) = self.floor_with_levels("_TR T")
		crate = self.sized("_TR Crate", 50, 50, 50, weight_per_unit=10, weight_uom="Kg")
		self.receive(crate, a.name, qty=50)
		from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

		notes = []
		for who, qty in (("Near", 8), ("Far", 16)):
			note = make_delivery_note(self.order(who, [(crate, qty)], a.name))
			note.insert()
			notes.append(note)
		trip = frappe.new_doc("Delivery Trip")
		trip.update({"company": self.company, "departure_time": nowdate()})
		for n in notes:
			trip.append("delivery_stops", {"customer": n.customer, "delivery_note": n.name})
		trip.flags.ignore_mandatory = trip.flags.ignore_links = trip.flags.ignore_validate = True
		trip.insert()
		self.assertEqual(truck.get_plan(trip.name), {"sizes": []})  # no vehicle sizes yet
		for name in frappe.get_all("WMS Settings", pluck="name"):
			doc = frappe.get_doc("WMS Settings", name)
			doc.load_fill_percent = 100
			doc.append(
				"vehicle_sizes", {"size_name": "Van", "length": 4, "width": 1, "height": 1, "max_kg": 200}
			)
			doc.save()
		plan = truck.get_plan(trip.name)
		# one crate is 0.125 m³: 2 m for the far stop against the cabin, then 1 m for the near one
		self.assertEqual([(s["stop"], s["from"], s["to"]) for s in plan["stops"]], [(2, 0, 2), (1, 2, 3)])
		self.assertEqual(plan["kg"], 240)
		self.assertEqual(plan["warnings"], ["40 kg too heavy for this vehicle."])
