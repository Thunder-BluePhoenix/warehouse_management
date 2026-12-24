import frappe

from warehouse_management.api import move, warehouse_3d
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestMove(WMTestCase):
	undo, switch, order = test_wave.TestWave.undo, test_wave.TestWave.switch, test_wave.TestWave.order
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		self.switch(1, "enable_map_moves")

	def on(self, item, warehouse):
		return frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0

	def test_a_move_is_a_stock_transfer(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV A")
		part = self.item("_MV Part")
		self.receive(part, a.name, qty=10)
		out = move.move_item(part, a.name, b.name, qty=4)
		entry = frappe.get_doc("Stock Entry", out["stock_entry"])
		self.assertEqual((entry.docstatus, entry.purpose, len(entry.items)), (1, "Material Transfer", 1))
		self.assertEqual((self.on(part, a.name), self.on(part, b.name)), (6, 4))
		for qty in (0, -1, 7):
			with self.assertRaises(frappe.ValidationError):
				move.move_item(part, a.name, b.name, qty=qty)
		with self.assertRaises(frappe.ValidationError):  # nowhere to go
			move.move_item(part, a.name, a.name, qty=1)

	def test_off_or_not_allowed_moves_nothing(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV B")
		part = self.item("_MV Part")
		self.receive(part, a.name, qty=5)
		viewer = self.user("mv-viewer@example.com", "Sales User")
		frappe.set_user(viewer)
		self.addCleanup(frappe.set_user, "Administrator")
		self.assertFalse(move.can_move())
		with self.assertRaises(frappe.PermissionError):
			move.move_item(part, a.name, b.name, qty=1)
		frappe.set_user("Administrator")
		self.switch(0, "enable_map_moves")
		for call in (
			lambda: move.get_movable(part, a.name),
			lambda: move.move_item(part, a.name, b.name, qty=1),
		):
			with self.assertRaises(frappe.PermissionError):
				call()
		self.assertFalse(any(p["moves"] for p in warehouse_3d.get_user_access()["profiles"].values()))
		self.assertEqual(self.on(part, a.name), 5)

	def test_promised_stock_stays(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV C")
		part = self.item("_MV Part")
		self.receive(part, a.name, qty=10)
		self.order("One", [(part, 7)], a.name)
		self.assertEqual(
			{k: move.get_movable(part, a.name)[k] for k in ("have", "free")}, {"have": 10, "free": 3}
		)
		with self.assertRaises(frappe.ValidationError):
			move.move_item(part, a.name, b.name, qty=4)
		move.move_item(part, a.name, b.name, qty=3)
		self.assertEqual(self.on(part, b.name), 3)

	def test_serial_nos_and_batches_are_chosen(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV D")
		serial = self.item("_MV Serial", has_serial_no=1)
		self.receive(serial, a.name, qty=2, use_serial_batch_fields=1, serial_no="_MV-1\n_MV-2")
		self.assertEqual(move.get_movable(serial, a.name)["serials"], ["_MV-1", "_MV-2"])
		with self.assertRaises(frappe.ValidationError):
			move.move_item(serial, a.name, b.name, qty=1)
		move.move_item(serial, a.name, b.name, serial_no="_MV-2")
		self.assertEqual(frappe.db.get_value("Serial No", "_MV-2", "warehouse"), b.name)
		self.assertEqual(frappe.db.get_value("Serial No", "_MV-1", "warehouse"), a.name)

		lot = self.item("_MV Lot", has_batch_no=1)
		for batch, qty in (("_MV-OLD", 3), ("_MV-NEW", 5)):
			frappe.get_doc(doctype="Batch", batch_id=batch, item=lot).insert()
			self.receive(lot, a.name, qty=qty, use_serial_batch_fields=1, batch_no=batch)
		frappe.db.set_value("Batch", "_MV-OLD", "expiry_date", "2020-01-01")  # it still has to be moved away
		self.assertEqual(
			[(r["name"], r["free"]) for r in move.get_movable(lot, a.name)["batches"]],
			[("_MV-OLD", 3), ("_MV-NEW", 5)],
		)
		for kw in ({"qty": 1}, {"qty": 4, "batch_no": "_MV-OLD"}):
			with self.assertRaises(frappe.ValidationError):
				move.move_item(lot, a.name, b.name, **kw)
		move.move_item(lot, a.name, b.name, qty=3, batch_no="_MV-OLD")
		self.assertEqual([r["name"] for r in move.get_movable(lot, b.name)["batches"]], ["_MV-OLD"])

	def test_out_of_a_tote(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV E")
		part = self.item("_MV Part")
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_MV-T1", company=self.company, location=a.name
		).insert()
		self.receive(part, tote.warehouse, qty=6)
		self.receive(part, a.name, qty=1)
		row = next(r for r in warehouse_3d.get_level_items(a.name) if r.get("t"))
		self.assertEqual(move.get_movable(part, a.name, row["t"])["have"], 6)
		move.move_item(part, a.name, b.name, qty=2, tote=row["t"])
		move.move_item(part, a.name, a.name, qty=1, tote=row["t"])  # onto the level it stands on
		self.assertEqual([self.on(part, w) for w in (tote.warehouse, a.name, b.name)], [3, 2, 2])

	def test_the_target_rules_still_apply(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV F")
		heavy = self.item("_MV Heavy", weight_per_unit=10, weight_uom="Kg")
		self.receive(heavy, a.name, qty=5)
		frappe.db.set_value("Warehouse", b.name, {"wt_max_weight_kg": 20, "wt_weight_limit_action": "Block"})
		with self.assertRaises(frappe.ValidationError):
			move.move_item(heavy, a.name, b.name, qty=3)
		move.move_item(heavy, a.name, b.name, qty=2)
		self.assertEqual(self.on(heavy, b.name), 2)

	def test_a_whole_tote(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_MV G")
		part = self.item("_MV Part", weight_per_unit=1, weight_uom="Kg")
		tote = frappe.get_doc(
			doctype="Storage Bin", bin_id="_MV-T2", company=self.company, location=a.name
		).insert()
		self.receive(part, tote.warehouse, qty=6)
		move.move_tote(tote.name, a.name, b.name)
		self.assertEqual(frappe.db.get_value("Storage Bin", tote.name, "location"), b.name)
		self.assertEqual(self.on(part, tote.warehouse), 6)  # the stock stays in the tote
		with self.assertRaises(frappe.ValidationError):  # an old map: it does not stand there any more
			move.move_tote(tote.name, a.name, b.name)
		self.switch(0, "enable_map_moves")
		with self.assertRaises(frappe.PermissionError):
			move.move_tote(tote.name, b.name, a.name)
