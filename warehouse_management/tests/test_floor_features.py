"""Problem pins, damage photos, zone owners and the live wall screen."""

import frappe
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from warehouse_management.api import owners, problems, wall
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestFloorFeatures(WMTestCase):
	undo, switch = test_wave.TestWave.undo, test_wave.TestWave.switch
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for field in (
			"enable_problem_pins",
			"enable_damage_photos",
			"enable_zone_owners",
			"enable_wall_screen",
			*(f"owner_show_{m}" for m in ("fill", "counts", "overfull", "problems")),
			*(f"wall_show_{m}" for m in ("problems", "overfull", "expiry")),
		):
			self.switch(1, field)
		self.switch(None, "problem_assignee")
		self.switch(None, "problem_types")
		self.worker = self.user("ff-worker@example.com", "Stock User")
		self.keeper = self.user("ff-keeper@example.com", "Stock User")

	def todos(self, problem, status="Open"):
		return frappe.get_all(
			"ToDo", {"reference_name": problem, "status": status}, pluck="allocated_to", order_by="creation"
		)

	def test_a_problem_from_report_to_fixed(self):
		floor, slot, (a, b) = self.floor_with_levels("_FF A")
		self.switch(self.keeper, "problem_assignee")
		self.switch(5, "problem_due_days")
		frappe.set_user(self.worker)
		name = problems.report("Leak", a.name, "Drips on <b>B1</b>")
		doc = frappe.get_doc("Warehouse Problem", name)
		self.assertEqual(
			(doc.company, doc.assigned_to, str(doc.due_date)),
			(self.company, self.keeper, add_days(nowdate(), 5)),
		)
		self.assertEqual(self.todos(name), [self.keeper])
		photo = frappe.get_doc(
			doctype="File",
			file_name="_ff.png",
			attached_to_doctype="Warehouse Problem",
			attached_to_name=name,
			is_private=1,
			content="not empty",
		).insert()

		problems.report("Broken rack", slot.name, assigned_to=self.worker)
		found = problems.get_problems(floor.name)
		self.assertEqual({p["location"] for p in found}, {a.name, slot.name})
		pin = next(p for p in found if p["name"] == name)
		self.assertEqual((pin["floor"], pin["slot"]), (floor.name, slot.name))
		self.assertEqual((pin["photos"], pin["overdue"]), ([photo.file_url], False))
		self.assertEqual(problems.get_place(slot.name)["level"], a.name)
		self.assertEqual(problems.get_problems(b.name), [])

		doc.reload()
		doc.assigned_to = self.worker  # handed over: the first one is done with it
		doc.save()
		self.assertEqual((self.todos(name), self.todos(name, "Closed")), ([self.worker], [self.keeper]))
		problems.mark_fixed(name)
		doc.reload()
		self.assertEqual((doc.status, doc.fixed_by, self.todos(name)), ("Fixed", self.worker, []))
		self.assertEqual(len(problems.get_problems(floor.name)), 1)

	def test_problems_off_and_not_allowed(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_FF B")
		problems.report("Leak", a.name)
		stranger = self.user("ff-stranger@example.com", "Employee")
		self.assertRaises(frappe.ValidationError, problems.report, "Leak", a.name, assigned_to=stranger)
		self.assertRaises(frappe.ValidationError, problems.report, "Leak")
		frappe.set_user(stranger)
		self.assertRaises(frappe.PermissionError, problems.report, "Leak", a.name)
		self.assertRaises(frappe.PermissionError, problems.get_problems, floor.name)
		frappe.set_user("Administrator")
		self.switch(0, "enable_problem_pins")
		self.assertRaises(frappe.PermissionError, problems.report, "Leak", a.name)
		self.assertEqual(problems.get_problems(floor.name), [])

	def test_damage_on_a_receipt(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_FF C")
		part = self.item("_FF Part")
		supplier = frappe.db.get_value("Supplier", {"disabled": 0}) or (
			frappe.get_doc(doctype="Supplier", supplier_name="_FF Supplier").insert().name
		)
		receipt = frappe.get_doc(
			doctype="Purchase Receipt",
			company=self.company,
			supplier=supplier,
			transporter_name="Fast Lorries",
			lr_no="KA-01",
			items=[{"item_code": part, "qty": 2, "rate": 10, "warehouse": a.name}],
		)
		receipt.flags.ignore_mandatory = True
		receipt.insert()
		self.assertEqual(
			problems.get_damage("Purchase Receipt", receipt.name),
			{"enabled": True, "location": a.name, "items": [part], "reports": 0},
		)
		self.switch(0, "enable_problem_pins")  # the two are separate features
		args = {"reference_doctype": "Purchase Receipt", "reference_name": receipt.name}
		doc = frappe.get_doc(
			"Warehouse Problem", problems.report("Damaged goods", a.name, item_code=part, **args)
		)
		self.assertEqual((doc.supplier, doc.transporter, doc.vehicle_no), (supplier, "Fast Lorries", "KA-01"))
		self.assertEqual(problems.get_damage("Purchase Receipt", receipt.name)["reports"], 1)
		self.switch(1, "enable_problem_pins")
		self.assertEqual(problems.get_problems(floor.name), [])  # a claim, not a pin
		self.assertRaises(
			frappe.ValidationError, problems.report, "Leak", reference_doctype="Item", reference_name=part
		)
		self.switch(0, "enable_damage_photos")
		self.assertFalse(problems.get_damage("Purchase Receipt", receipt.name)["enabled"])
		self.assertRaises(frappe.PermissionError, problems.report, "Damaged goods", a.name, **args)

	def test_zone_owners(self):
		building = self.wh("_FF D B", "Building", wt_responsible=self.keeper)
		floor = self.wh("_FF D F", "Floor", building.name)
		cold = self.wh("_FF D Cold", "Zone", floor.name, wt_responsible=self.worker)
		levels = []
		for i, parent in enumerate((cold.name, floor.name)):
			slot = self.wh(f"_FF D S{i}", "Slot", parent)
			levels += [self.wh(f"_FF D L{i}{n}", "Level", slot.name, is_group=0).name for n in range(2)]
		part = self.item("_FF Part")
		self.receive(part, levels[0], qty=5)
		self.assertEqual(owners.responsible_for(levels[0]), self.worker)  # the nearest one counts
		self.assertEqual(owners.responsible_for(levels[2]), self.keeper)

		name = problems.report("Leak", levels[0])  # goes to the person responsible there
		self.assertEqual(frappe.db.get_value("Warehouse Problem", name, "assigned_to"), self.worker)
		problems.report("Leak", floor.name)

		out = owners.get_owners(floor.name)
		areas = {a["warehouse"]: a for a in out["areas"]}
		self.assertEqual(set(areas), {cold.name, building.name})
		pick = ("levels", "used", "uncounted", "overfull", "problems")
		self.assertEqual([areas[cold.name][k] for k in pick], [2, 1, 1, 0, 1])
		self.assertEqual([areas[building.name][k] for k in pick], [2, 0, 0, 0, 1])
		self.assertEqual(out["level_area"][levels[3]], building.name)

		frappe.db.set_value("Warehouse", building.name, "wt_responsible", None)
		self.assertIsNone(owners.get_owners(floor.name)["areas"][-1]["person"])
		self.switch(0, "owner_show_fill")
		self.assertNotIn("used", owners.get_owners(floor.name)["areas"][0])
		self.switch(0, "enable_zone_owners")
		self.assertRaises(frappe.PermissionError, owners.get_owners, floor.name)
		self.assertIsNone(owners.responsible_for(levels[0]))

	def test_wall_screen(self):
		self.switch(20, "wall_seconds")
		floor, _slot, (a, b) = self.floor_with_levels("_FF E")
		building = frappe.db.get_value("Warehouse", floor.name, "parent_warehouse")
		self.assertEqual(wall.get_floors(building), [{"id": floor.name, "seconds": 20}])
		part = self.item("_FF Part")
		self.receive(part, a.name, qty=5)
		problems.report("Leak", b.name)

		seen = wall.get_wall(floor.name, alerts=1)
		self.assertEqual([m["levels"] for m in seen["moves"]], [[a.name]])
		self.assertIn("+5", seen["moves"][0]["text"])
		self.assertEqual(seen["moves_today"], 1)
		self.assertEqual([(x["kind"], x["level"]) for x in seen["alerts"]], [("problem", b.name)])
		later = str(add_to_date(now_datetime(), seconds=1))
		self.assertEqual(wall.get_wall(floor.name, since=later)["moves"], [])  # nothing twice
		self.assertNotIn("alerts", wall.get_wall(floor.name))
		self.switch(0, "wall_show_problems")
		self.assertEqual(wall.get_wall(floor.name, alerts=1)["alerts"], [])

		self.switch(0, "enable_wall_screen")
		self.assertRaises(frappe.PermissionError, wall.get_floors, building)
		self.assertRaises(frappe.PermissionError, wall.get_wall, floor.name)
