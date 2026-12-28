import frappe
from frappe.tests import IntegrationTestCase

from warehouse_management.api import (
	demo,
	history,
	insights,
	owners,
	practice,
	problems,
	refill,
	scan,
	shop,
	wave,
)
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class TestInsights(IntegrationTestCase):
	"""The demo warehouse is the fixture: it holds one case for every view and check."""

	def setUp(self):
		frappe.set_user("Administrator")
		if frappe.db.exists("Company", demo.COMPANY):
			self.skipTest("a demo warehouse is already on this site")
		settings_for().db_set("enable_demo_warehouse", 1)
		frappe.clear_document_cache("WMS Settings", settings_for().name)
		frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
		frappe.set_user(self.user("System Manager"))  # that role alone must do
		self.building = demo.create_demo()["warehouse"]
		self.assertEqual(frappe.session.user, "wms-system-manager@example.com")
		frappe.set_user("Administrator")
		self.settings = frappe.get_doc("WMS Settings", demo.COMPANY)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_cache()

	def user(self, role):
		return (
			frappe.get_doc(
				doctype="User",
				email=f"wms-{frappe.scrub(role).replace('_', '-')}@example.com",
				first_name=role,
				send_welcome_email=0,
				roles=[{"role": role}],
			)
			.insert()
			.name
		)

	def colors(self, view):
		levels = insights.get_level_colors(self.building, view)["levels"]
		return {name.split(" ")[0]: c[0] for name, c in levels.items()}

	def check(self, key):
		return next(c for c in insights.get_health(demo.COMPANY)["checks"] if c["key"] == key)

	def test_views(self):
		self.assertEqual(self.colors("Stock Value")["C105"], 4)
		safety = self.colors("Safety")
		self.assertEqual((safety["A101"], safety["B302"], safety["B101"]), (0, 2, 3))
		traffic = self.colors("Traffic")
		self.assertEqual((traffic["A101"], traffic["C105"]), (4, 0))
		self.assertEqual(traffic["C103"], 1)  # its tote's movement counts at the level
		self.assertNotIn("C301", traffic)  # empty and unused
		idle = self.colors("Idle Stock")
		self.assertEqual((idle["A101"], idle["C101"], idle["C105"]), (0, 1, 2))
		self.assertEqual(self.colors("Expiry"), {"B202": 0, "B103": 1, "B102": 2})

	def test_health(self):
		self.assertEqual({r["warehouse"][:4] for r in self.check("idle")["rows"]}, {"C104", "C105", "C205"})
		self.assertEqual([r["bad"] for r in self.check("expiry")["rows"]], [True, False])
		self.assertEqual({r["warehouse"][:4] for r in self.check("overfull")["rows"]}, {"A101", "B101"})
		self.assertEqual(
			self.check("counts")["count"], 16 + 32
		)  # two in the rack hall hold only a tote; 32 are in the store's basement
		self.assertTrue(all(r["floor"] and r["slot"] for r in self.check("counts")["rows"]))

	def test_refills(self):
		moves = [
			(m["item_code"].split("-")[-1], (m["tote"] or m["source"]).split(" ")[0], m["qty"])
			for m in refill.get_refills(self.building)["moves"]
		]
		self.assertEqual(
			moves,
			[
				("GREASE", "B103", 30),  # not B102: that batch has expired
				("BELT", "WMS-DEMO-TOTE-1", 20),
				("BELT", "C101", 21),
				("FILTER", "WMS-DEMO-TOTE-2", 25),
				("FILTER", "A201", 23),
			],
		)

	def test_off_means_refused(self):
		self.settings.enable_safety_view = self.settings.enable_health_check = 0
		self.settings.save()
		self.assertRaises(frappe.PermissionError, insights.get_level_colors, self.building, "Safety")
		self.assertRaises(frappe.PermissionError, insights.get_health, demo.COMPANY, self.building)
		self.colors("Traffic")  # the others stay
		self.settings.enable_color_by = 0
		self.settings.save()
		self.assertRaises(frappe.PermissionError, insights.get_level_colors, self.building, "Traffic")

	def test_value_only_for_chosen_roles(self):
		user = self.user("Stock User")
		frappe.set_user(user)
		self.assertRaises(frappe.PermissionError, insights.get_level_colors, self.building, "Stock Value")
		idle = self.check("idle")
		self.assertEqual(idle["count"], 3)
		self.assertIsNone(idle["value"])
		self.assertFalse(any("value" in r for r in idle["rows"]))
		self.assertRaises(frappe.PermissionError, demo.remove_demo)

		frappe.set_user("Administrator")
		self.settings.append("value_roles", {"role": "Stock User"})
		self.settings.save()
		frappe.set_user(user)
		self.assertEqual(self.colors("Stock Value")["C105"], 4)

	def test_wave(self):
		orders = frappe.get_all("Sales Order", {"company": demo.COMPANY}, pluck="name")
		pick = wave.create_wave(orders, self.building)["pick_list"]
		rows = scan.get_pick(pick)["rows"]
		self.assertEqual(
			{r["warehouse"][:4]: r["qty"] for r in rows}, {"A101": 8, "A102": 8, "A103": 4, "C105": 1}
		)
		for r in rows:
			scan.record_pick(pick, r["item_code"], r["qty"], r["warehouse"])
		scan.finish_pick(pick)
		self.assertEqual(len(wave.sort_scan(pick, demo.PREFIX + "BEARING", 8)["placed"]), 2)
		story = history.get_history(demo.PREFIX + "BEARING")["events"]
		self.assertEqual((story[0]["what"], story[0]["qty"], story[-1]["what"]), ("Picked", 8, "Received"))
		self.test_remove_leaves_nothing()  # with a wave half way

	def test_problems_and_owner(self):
		self.assertEqual(len(problems.get_problems(self.building)), len(demo.PROBLEMS))
		(hall,) = owners.get_owners(self.building)["areas"]
		self.assertEqual((hall["person"], hall["problems"]), ("System Manager", 2))

	def test_demo_store(self):
		store = f"Demo Store - {demo.ABBR}"
		frappe.set_user("Administrator")
		self.assertTrue(shop.get_gaps(store)["rows"])
		self.assertTrue(shop.get_sizes(store)["rows"])
		before = shop.get_live(store)
		self.assertGreater(before["count"], 0)
		frappe.set_user("wms-system-manager@example.com")
		demo.demo_sale()
		frappe.set_user("Administrator")
		self.assertGreater(shop.get_live(store)["count"], before["count"])

	def test_practice(self):
		main = settings_for()

		def switch(on):
			main.db_set("enable_practice_mode", on)
			frappe.clear_document_cache("WMS Settings", main.name)

		switch(0)
		self.assertRaises(frappe.PermissionError, practice.get_practice)
		switch(1)
		real = frappe.db.get_value("Item", {"name": ["not like", demo.PREFIX + "%"], "disabled": 0})
		frappe.set_user(self.user("Stock User"))
		at = practice.get_practice()
		for code in (at["item"], at["level"], at["tote"], *at["tote_levels"], at["history_item"]):
			practice.resolve(code)
		line = {"item_code": at["item"], "qty": 5, "target": at["level"]}
		scan.putaway(at["source"], [line])
		scan.move_tote(at["tote"], at["tote_levels"][0])
		self.assertIn("<svg", practice.get_qr(at["level"]))
		if real:
			scan.resolve(real)
			self.assertRaises(frappe.ValidationError, practice.resolve, real)

		frappe.set_user("Administrator")
		pick = practice.start_pick()
		self.assertEqual(practice.start_pick(), pick)  # the open one, not a second
		self.assertEqual(scan.get_pick(pick)["orders"], len(demo.ORDERS))

	def test_remove_leaves_nothing(self):
		frappe.set_user("wms-system-manager@example.com")
		demo.remove_demo()
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Company", demo.COMPANY))
		self.assertFalse(frappe.db.exists("WMS Settings", demo.COMPANY))
		for doctype, filters in {
			"Warehouse": {"company": demo.COMPANY},
			"Warehouse UOM Capacity": {"parent": ["like", f"%- {demo.ABBR}"]},
			"Stock Ledger Entry": {"company": demo.COMPANY},
			"Storage Bin": {"name": ["like", demo.PREFIX + "%"]},
			"Storage Bin Movement": {"storage_bin": ["like", demo.PREFIX + "%"]},
			"Refill Rule": {"item_code": ["like", demo.PREFIX + "%"]},
			"Warehouse Problem": {"company": demo.COMPANY},
			"ToDo": {"reference_type": "Warehouse Problem", "description": ["like", f"%- {demo.ABBR}%"]},
			"Customer": {"name": ["like", demo.PREFIX + "%"]},
			"Sales Order": {"company": demo.COMPANY},
			"Pick List": {"company": demo.COMPANY},
			"Delivery Note": {"company": demo.COMPANY},
			"Packing Slip Item": {"item_code": ["like", demo.PREFIX + "%"]},
			"Item": {"name": ["like", demo.PREFIX + "%"]},
			"Batch": {"name": ["like", demo.PREFIX + "%"]},
			"Sales Invoice": {"company": demo.COMPANY},
			"WMS Settings": {"name": ["like", "WMS Demo%"]},
			"Item Attribute": {"name": ["like", "Demo %"]},
		}.items():
			self.assertFalse(frappe.db.exists(doctype, filters), doctype)
