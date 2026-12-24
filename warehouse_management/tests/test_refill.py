import frappe
from frappe.utils import add_days, nowdate

from warehouse_management.api import refill
from warehouse_management.tests.test_wm_features import WMTestCase
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class TestRefill(WMTestCase):
	def setUp(self):
		frappe.db.savepoint("refill")
		self.addCleanup(self.undo)
		frappe.db.set_value("Refill Rule", {"disabled": 0}, "disabled", 1)  # only this test's rules count
		self.switch(1)

	def undo(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="refill")
		frappe.clear_cache()

	def switch(self, on):
		for name in frappe.get_all("WMS Settings", pluck="name"):
			frappe.db.set_value("WMS Settings", name, "enable_replenishment", on)
			frappe.clear_document_cache("WMS Settings", name)

	def rule(self, item, level, low, high):
		return frappe.get_doc(
			doctype="Refill Rule", item_code=item, warehouse=level.name, min_qty=low, max_qty=high
		).insert()

	def moves(self, warehouse=None):
		return [(m["source"], m["target"], m["qty"]) for m in refill.get_refills(warehouse)["moves"]]

	def qty(self, item, warehouse):
		return frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0

	def test_refill_from_low_to_max(self):
		floor, _slot, (face, far, near) = self.floor_with_levels("_RF A", 3)
		_f, _s, (elsewhere,) = self.floor_with_levels("_RF B", 1)  # another building: never a source
		part = self.item("_RF Part")
		self.rule(part, face, 5, 20)
		for level, qty in ((face, 6), (far, 30), (near, 4), (elsewhere, 100)):
			self.receive(part, level.name, qty=qty)
		self.assertEqual(self.moves(), [])  # 6 is above the minimum of 5

		frappe.db.set_value("Refill Rule", {"item_code": part}, "min_qty", 6)
		self.assertEqual(self.moves(floor.name), [(near.name, face.name, 4), (far.name, face.name, 10)])
		self.assertEqual(self.moves(elsewhere.name), [])

		refill.refill(part, near.name, face.name, 4)
		self.assertEqual((self.qty(part, face.name), self.qty(part, near.name)), (10, 0))
		self.assertEqual(self.moves(), [(far.name, face.name, 10)])  # above its minimum, but not full yet
		for source, target, qty in (
			(far.name, face.name, 11),  # above the maximum: 10 + 11 > 20
			(far.name, near.name, 1),  # not a picking level
			(near.name, face.name, 1),  # nothing left there
			(face.name, face.name, 1),
			(elsewhere.name, face.name, 0),
		):
			with self.assertRaises(frappe.ValidationError):
				refill.refill(part, source, target, qty)
		refill.refill(part, far.name, face.name, 10)
		self.assertEqual(self.qty(part, face.name), 20)
		self.assertFalse(frappe.db.get_value("Refill Rule", {"item_code": part}, "refilling"))

	def test_short_when_the_building_has_none(self):
		_floor, _slot, (face, other) = self.floor_with_levels("_RF S")
		part = self.item("_RF Short")
		self.rule(part, face, 5, 20)
		self.receive(part, other.name, qty=3)
		result = refill.get_refills()
		self.assertEqual([m["qty"] for m in result["moves"]], [3])
		self.assertEqual([(s["target"], s["missing"]) for s in result["short"]], [(face.name, 17)])

	def test_promised_stock_stays_and_picked_stock_is_gone(self):
		_floor, _slot, (face, reserve) = self.floor_with_levels("_RF P")
		part = self.item("_RF Promised")
		self.rule(part, face, 5, 20)
		self.receive(part, face.name, qty=10)
		self.receive(part, reserve.name, qty=20)
		frappe.get_doc(doctype="Stock Hold", item_code=part, warehouse=reserve.name, qty=2).insert()
		pick = frappe.get_doc(
			doctype="Pick List",
			company=self.company,
			purpose="Material Transfer",
			pick_manually=1,
			locations=[
				{"item_code": part, "warehouse": w, "qty": q, "stock_qty": q, "conversion_factor": 1}
				for w, q in ((face.name, 8), (reserve.name, 7))
			],
		).insert()
		# still on the shelf: not due, although the pick is planned
		self.assertEqual(self.moves(), [])
		frappe.db.set_value("Pick List Item", pick.locations[0].name, "picked_qty", 8)
		# 10 - 8 picked = 2 left, so 18 are needed; 20 - 7 planned - 2 held = 11 may leave the reserve
		self.assertEqual(self.moves(), [(reserve.name, face.name, 11)])
		with self.assertRaises(frappe.ValidationError):
			refill.refill(part, reserve.name, face.name, 12)
		refill.refill(part, reserve.name, face.name, 11)
		self.assertEqual(self.qty(part, reserve.name), 9)

	def test_batches_first_expiring_first_and_never_expired(self):
		_floor, _slot, (face, a, b, c) = self.floor_with_levels("_RF E", 4)
		part = self.item("_RF Batched", has_batch_no=1, has_expiry_date=1)
		self.rule(part, face, 0, 12)
		for level, batch, days in ((a, "_RF-LATE", 90), (b, "_RF-SOON", 10), (c, "_RF-DEAD", -3)):
			frappe.get_doc(
				doctype="Batch",
				batch_id=batch,
				item=part,
				manufacturing_date=add_days(nowdate(), -100),
				expiry_date=add_days(nowdate(), 100),
			).insert()
			self.receive(part, level.name, qty=10, use_serial_batch_fields=1, batch_no=batch)
			frappe.db.set_value("Batch", batch, "expiry_date", add_days(nowdate(), days))
		moves = refill.get_refills()["moves"]
		self.assertEqual([(m["batch_no"], m["qty"]) for m in moves], [("_RF-SOON", 10), ("_RF-LATE", 2)])
		with self.assertRaises(frappe.ValidationError):
			refill.refill(part, b.name, face.name, 10)  # which batch?
		refill.refill(part, b.name, face.name, 10, batch_no="_RF-SOON")
		self.assertEqual(self.qty(part, face.name), 10)

	def test_totes_and_serial_nos(self):
		_floor, _slot, (face, reserve) = self.floor_with_levels("_RF T")
		part = self.item("_RF Serial", has_serial_no=1)
		self.rule(part, face, 0, 2)
		totes = [
			frappe.get_doc(
				doctype="Storage Bin", bin_id=f"_RF-T{i}", company=self.company, location=level.name
			).insert()
			for i, level in enumerate((reserve, face))
		]
		serials = "_RF-SN-1\n_RF-SN-2\n_RF-SN-3"
		self.receive(part, totes[0].warehouse, qty=3, use_serial_batch_fields=1, serial_no=serials)
		(move,) = refill.get_refills()["moves"]
		self.assertEqual((move["source"], move["tote"], move["qty"]), (totes[0].warehouse, "_RF-T0", 2))
		with self.assertRaises(frappe.ValidationError):
			refill.refill(part, totes[0].warehouse, face.name, 1)  # which serial no?
		# into the tote that stands on the picking level: it counts as being there
		refill.refill(part, totes[0].warehouse, "_RF-T1", serial_no="_RF-SN-3")
		self.assertEqual(frappe.db.get_value("Serial No", "_RF-SN-3", "warehouse"), totes[1].warehouse)
		self.assertEqual(self.qty(part, totes[1].warehouse), 1)

	def test_off_means_refused(self):
		_floor, _slot, (face, reserve) = self.floor_with_levels("_RF O")
		part = self.item("_RF Off")
		self.rule(part, face, 0, 5)
		self.receive(part, reserve.name, qty=5)
		self.assertEqual(len(self.moves()), 1)
		self.switch(0)
		self.assertRaises(frappe.PermissionError, refill.get_refills)
		self.assertRaises(frappe.PermissionError, refill.refill, part, reserve.name, face.name, 5)
		# on elsewhere, off here
		frappe.get_doc(doctype="WMS Settings", settings_name="_RF On", enable_replenishment=1).insert()
		self.assertFalse(settings_for(face.name).enable_replenishment)
		self.assertEqual(self.moves(), [])

	def test_stock_user_refills_but_does_not_set_rules(self):
		_floor, _slot, (face, reserve) = self.floor_with_levels("_RF U")
		part = self.item("_RF User")
		rule = self.rule(part, face, 0, 5)
		self.receive(part, reserve.name, qty=5)
		user = frappe.get_doc(
			doctype="User",
			email="wms-refill@example.com",
			first_name="Refill",
			send_welcome_email=0,
			roles=[{"role": "Stock User"}],
		).insert()
		frappe.set_user(user.name)
		self.assertEqual(self.moves(), [(reserve.name, face.name, 5)])
		refill.refill(part, reserve.name, face.name, 5)
		self.assertRaises(frappe.PermissionError, frappe.get_doc("Refill Rule", rule.name).save)

	def test_rule_checks(self):
		_floor, slot, (face, _other) = self.floor_with_levels("_RF R")
		part = self.item("_RF Rule")
		self.rule(part, face, 0, 5)
		self.assertRaises(frappe.DuplicateEntryError, self.rule, part, face, 0, 5)
		other = self.item("_RF Rule 2")
		self.assertRaises(frappe.ValidationError, self.rule, other, slot, 0, 5)  # not a level
		self.assertRaises(frappe.ValidationError, self.rule, other, face, 5, 5)
		self.assertRaises(frappe.ValidationError, self.rule, other, face, 0, 2.5)  # half a piece
