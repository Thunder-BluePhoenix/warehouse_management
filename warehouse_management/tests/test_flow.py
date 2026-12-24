"""Quarantine, the danger check, the walking route, the task queue and issue to production."""

import frappe
from frappe.utils import add_to_date, now_datetime, nowdate

from warehouse_management.api import danger, production, quarantine, route, scan, tasks
from warehouse_management.api import warehouse_3d as api
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestFlow(WMTestCase):
	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for flag in ("quarantine", "danger_check", "walking_route", "task_queue", "production_issue"):
			self.switch(1, f"enable_{flag}")
		for field in ("quarantine_role", "route_start", "route_end", "default_putaway_source", "task_order"):
			self.switch(None, field)
		self.switch(0, "quarantine_needs_inspection")
		self.switch("Warn", "danger_action")

	def transfer(self, item, source, target, qty=1, kind="Material Transfer"):
		return frappe.get_doc(
			doctype="Stock Entry",
			stock_entry_type=kind,
			company=self.company,
			items=[{"item_code": item, "qty": qty, "s_warehouse": source, "t_warehouse": target}],
		).insert()

	def pick(self, rows):
		return frappe.get_doc(
			doctype="Pick List",
			company=self.company,
			purpose="Material Transfer",
			pick_manually=1,
			locations=[
				{"item_code": i, "qty": q, "stock_qty": q, "conversion_factor": 1, "warehouse": wh}
				for i, q, wh in rows
			],
		).insert()

	def test_quarantine_holds_until_released(self):
		floor, _slot, (wait, good) = self.floor_with_levels("_FL Q")
		frappe.db.set_value("Warehouse", wait.name, "is_rejected_warehouse", 1)
		drug = self.item("_FL Drug")
		self.receive(drug, wait.name, qty=10)
		(row,) = quarantine.get_waiting(floor.name)["rows"]
		self.assertEqual((row["warehouse"], row["floor"]), (wait.name, floor.name))

		order = self.order("Quick", [(drug, 2)], wait.name)
		from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

		note = make_delivery_note(order)
		note.insert()
		self.assertRaises(frappe.ValidationError, note.submit)

		role = frappe.get_doc(doctype="Role", role_name="_FL Inspector").insert().name
		self.switch(role, "quarantine_role")
		frappe.set_user(self.user("fl-worker@example.com", "Stock User"))
		out = self.transfer(drug, wait.name, good.name, 4)
		self.assertRaises(frappe.PermissionError, out.submit)
		frappe.set_user("Administrator")
		inspector = self.user("fl-inspector@example.com", "Stock User")
		frappe.get_doc("User", inspector).add_roles(role)
		frappe.set_user(inspector)
		self.switch(1, "quarantine_needs_inspection")
		out = self.transfer(drug, wait.name, good.name, 4)
		self.assertRaises(frappe.ValidationError, out.submit)
		self.transfer(drug, wait.name, None, 1, "Material Issue").submit()  # what failed may be scrapped
		self.switch(0, "quarantine_needs_inspection")
		self.transfer(drug, wait.name, good.name, 4).submit()

		frappe.set_user("Administrator")
		self.switch("Accounts User", "quarantine_role")
		self.switch(0, "enable_quarantine")
		self.transfer(drug, wait.name, good.name, 1).submit()  # off means off
		self.assertRaises(frappe.PermissionError, quarantine.get_waiting, floor.name)

	def test_a_tote_in_quarantine(self):
		_floor, _slot, (wait, good) = self.floor_with_levels("_FL T")
		frappe.db.set_value("Warehouse", wait.name, "is_rejected_warehouse", 1)
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_FL-T1", bin_type="Tote", company=self.company, location=wait.name
		).insert()
		tote.reload()

		def rejected():
			return frappe.db.get_value("Warehouse", tote.warehouse, "is_rejected_warehouse")

		self.assertEqual(rejected(), 1)  # Pick Lists pass it by
		drug = self.item("_FL Drug")
		self.receive(drug, tote.warehouse, qty=3)
		self.switch(1, "quarantine_needs_inspection")
		self.assertRaises(frappe.ValidationError, scan.move_tote, tote.name, good.name)
		self.switch(0, "quarantine_needs_inspection")
		scan.move_tote(tote.name, good.name)
		self.assertEqual(rejected(), 0)

	def test_danger(self):
		root = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ["in", ["", None]]})
		fuel, acid = (
			frappe.get_doc(doctype="Item Group", item_group_name=n, parent_item_group=root).insert().name
			for n in ("_FL Fuel", "_FL Acid")
		)
		floor, slot, (a, b) = self.floor_with_levels("_FL D")
		petrol, bleach = self.item("_FL Petrol"), self.item("_FL Bleach")
		for item, group in ((petrol, fuel), (bleach, acid)):
			frappe.db.set_value("Item", item, "item_group", group)
			frappe.clear_document_cache("Item", item)
		for name in frappe.get_all("WMS Settings", pluck="name"):
			doc = frappe.get_doc("WMS Settings", name)
			doc.append("keep_apart", {"group_a": fuel, "group_b": acid, "metres": 5})
			doc.save()
		frappe.get_doc(doctype="Safety Point", point_type="Fire Extinguisher", beside=slot.name).insert()
		self.receive(petrol, a.name)
		self.assertEqual([r["title"] for r in danger.get_danger(floor.name)["rows"]], ["Fire Extinguisher"])
		frappe.clear_messages()
		self.receive(bleach, b.name)
		self.assertTrue(any("_FL Bleach" in str(m) for m in frappe.get_message_log()))
		found = danger.get_danger(floor.name)
		self.assertTrue(found["rows"][0]["bad"])
		self.assertIn("Extinguisher 0 m", found["rows"][0]["text"])
		self.assertEqual(set(found["levels"]), {a.name, b.name})
		self.switch("Block", "danger_action")
		self.assertRaises(frappe.ValidationError, self.receive, bleach, a.name)
		self.switch(0, "enable_danger_check")
		self.receive(bleach, a.name)

	def test_walk(self):
		floor = self.wh("_FL Walk Floor", "Floor")
		spots = {}
		for name, col in (("P", 1), ("Q", 9), ("R", 2), ("S", 8)):
			slot = self.wh(f"_FL Walk {name}", "Slot", floor.name, wt_row=1, wt_col=col)
			spots[name] = self.wh(f"_FL Walk {name}1", "Level", slot.name, is_group=0).name
		walk, metres = route.order([spots[n] for n in "PQRS"])
		self.assertEqual([w.split(" ")[2] for w in walk], ["P1", "R1", "S1", "Q1"])
		self.assertEqual(metres, 12)  # 8 bays of 1.5 m
		self.assertEqual(route.order(list(spots.values()), start=spots["Q"])[0][0], spots["Q"])
		self.assertEqual(route.order([], start=spots["Q"]), ([], 0))

		bolt = self.item("_FL Bolt")
		for wh in spots.values():
			self.receive(bolt, wh, qty=5)
		pick = self.pick([(bolt, 1, spots["Q"]), (bolt, 1, spots["P"]), (bolt, 1, spots["R"])])
		self.switch(spots["Q"], "route_start")
		self.assertEqual([r["level"] for r in scan.get_pick(pick.name)["rows"]], [spots[n] for n in "QRP"])
		self.assertEqual([r["args"]["pick_list"] for r in route.get_route(floor.name)["rows"]], [pick.name])
		found = route.get_route(floor.name, pick.name)
		self.assertEqual(found["path"], [spots[n] for n in "QRP"])
		scan.record_pick(pick.name, bolt, 1, spots["Q"])
		self.assertEqual(route.get_route(floor.name, pick.name)["path"], [spots[n] for n in "QRP"][1:])

	def test_tasks_go_to_one_person(self):
		floor, _slot, (a, _b) = self.floor_with_levels("_FL J")
		stage = self.wh("_FL Stage", None, is_group=0)
		self.switch(stage.name, "default_putaway_source")
		self.switch("Put Away\nPick", "task_order")
		bolt = self.item("_FL Bolt")
		self.receive(bolt, a.name, qty=5)
		self.receive(bolt, stage.name, qty=7)
		pick = self.pick([(bolt, 1, a.name)]).name
		one = self.user("fl-one@example.com", "Stock User")
		two = self.user("fl-two@example.com", "Stock User")

		def mine():
			return [(r["kind"], r["key"], r["by"]) for r in tasks.get_tasks(floor.name)["rows"]]

		frappe.set_user(one)
		self.assertEqual(mine(), [("Put Away", f"{bolt}|{stage.name}", None), ("Pick", pick, None)])
		tasks.take("Pick", pick)
		self.assertEqual(mine()[0], ("Pick", pick, one))  # my own come first
		self.assertRaises(frappe.PermissionError, tasks.take, "Pick", pick, two)
		frappe.set_user(two)
		self.assertRaises(frappe.ValidationError, tasks.take, "Pick", pick)
		self.assertRaises(frappe.PermissionError, tasks.drop, "Pick", pick)
		frappe.set_user("Administrator")
		tasks.take("Pick", pick, two)  # a supervisor may give it to somebody else
		self.assertEqual(mine()[-1], ("Pick", pick, two))
		frappe.db.set_value(
			"Warehouse Task", {"reference_key": pick}, "until", add_to_date(now_datetime(), hours=-1)
		)
		self.assertEqual(mine()[-1][2], None)  # free again
		self.assertRaises(frappe.ValidationError, tasks.take, "Pick", "no such pick")
		self.switch(0, "enable_task_queue")
		self.assertRaises(frappe.PermissionError, tasks.get_tasks)

	def test_issue_to_production(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_FL W")
		wip, done = (self.wh(f"_FL {n}", None, is_group=0).name for n in ("WIP", "Done"))
		pump, seal, body = self.item("_FL Pump"), self.item("_FL Seal"), self.item("_FL Body")
		self.receive(seal, a.name, qty=20)
		self.receive(body, b.name, qty=20)
		bom = frappe.get_doc(
			doctype="BOM",
			item=pump,
			company=self.company,
			quantity=1,
			items=[{"item_code": seal, "qty": 2, "rate": 1}, {"item_code": body, "qty": 1, "rate": 1}],
		).insert()
		bom.submit()
		work = frappe.get_doc(
			doctype="Work Order",
			production_item=pump,
			bom_no=bom.name,
			qty=5,
			company=self.company,
			wip_warehouse=wip,
			fg_warehouse=done,
			planned_start_date=nowdate(),
		)
		work.set_work_order_operations()
		work.get_items_and_operations_from_bom()
		for r in work.required_items:
			r.source_warehouse = a.name
		work.insert()
		work.submit()
		left = {r["item_code"]: r["left"] for r in production.get_material(work.name)["rows"]}
		self.assertEqual(left, {seal: 10, body: 5})
		self.assertRaises(
			frappe.ValidationError,
			production.issue,
			work.name,
			[{"item_code": seal, "qty": 11, "warehouse": a.name}],
		)
		production.issue(
			work.name,
			[
				{"item_code": seal, "qty": 4, "warehouse": a.name},
				{"item_code": body, "qty": 3, "warehouse": b.name},
			],
		)
		left = {r["item_code"]: r["left"] for r in production.get_material(work.name)["rows"]}
		self.assertEqual(left, {seal: 6, body: 2})
		work.reload()
		self.assertEqual((work.material_transferred_for_manufacturing, work.status), (2, "In Process"))
		self.switch(0, "enable_production_issue")
		self.assertRaises(
			frappe.PermissionError,
			production.issue,
			work.name,
			[{"item_code": body, "qty": 1, "warehouse": b.name}],
		)
