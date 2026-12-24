"""Client-owned stock, its billing, the client's page, and the tool store."""

import frappe
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from warehouse_management.api import clients, tools
from warehouse_management.tests import test_history, test_wave
from warehouse_management.tests.test_wm_features import WMTestCase


class TestClients(WMTestCase):
	undo, switch = test_wave.TestWave.undo, test_wave.TestWave.switch
	user = test_history.TestHistory.user

	def setUp(self):
		frappe.db.savepoint("wave")
		self.addCleanup(self.undo)
		for flag in ("client_stock", "client_billing", "client_window", "tool_store"):
			self.switch(1, f"enable_{flag}")
		for field in ("client_sees_locations", "client_sees_batches"):
			self.switch(0, field)

	def customer(self, name):
		return (
			frappe.get_doc(
				doctype="Customer",
				customer_name=name,
				customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}),
				territory=frappe.db.get_value("Territory", {"is_group": 0}),
			)
			.insert()
			.name
		)

	def on_day(self, days_ago, item, qty, target=None, source=None):
		entry = frappe.get_doc(
			doctype="Stock Entry",
			stock_entry_type="Material Transfer"
			if source and target
			else "Material Receipt"
			if target
			else "Material Issue",
			company=self.company,
			set_posting_time=1,
			posting_date=add_days(nowdate(), -days_ago),
			items=[
				{
					"item_code": item,
					"qty": qty,
					"t_warehouse": target,
					"s_warehouse": source,
					"basic_rate": 10,
				}
			],
		).insert()
		entry.submit()

	def rate(self, customer, **kw):
		return frappe.get_doc(
			doctype="Client Rate",
			customer=customer,
			company=self.company,
			storage_item=self.item("_CL Storage", is_stock_item=0),
			handling_item=self.item("_CL Handling", is_stock_item=0),
			**{
				"storage_basis": "Level per Day",
				"storage_rate": 10,
				"handling_in_rate": 1,
				"handling_out_rate": 2,
				**kw,
			},
		).insert()

	def test_whose_stock(self):
		acme, bolt_co = self.customer("_CL Acme"), self.customer("_CL Bolt Co")
		_floor, slot, (a, _b) = self.floor_with_levels("_CL O")
		_floor2, _slot2, (c, _d) = self.floor_with_levels("_CL P")
		tea, nut = self.item("_CL Tea"), self.item("_CL Nut")
		frappe.db.set_value("Item", nut, "wt_client", bolt_co)
		frappe.db.set_value("Warehouse", slot.name, "wt_client", acme)
		self.receive(tea, a.name, qty=5)
		self.receive(nut, a.name, qty=6)  # on Acme's rack: Acme's, whatever the item says
		self.receive(nut, c.name, qty=7)
		self.receive(tea, c.name, qty=8)  # nobody's: our own

		def of(customer):
			return {(r.level, r.item_code): r.qty for r in clients.client_stock(customer, self.company)}

		self.assertEqual(of(acme), {(a.name, tea): 5, (a.name, nut): 6})
		self.assertEqual(of(bolt_co), {(c.name, nut): 7})
		rows = clients.stock_report(frappe._dict(company=self.company))
		self.assertEqual({(r["customer"], r["qty"]) for r in rows}, {(acme, 5), (acme, 6), (bolt_co, 7)})
		self.switch(0, "enable_client_stock")
		self.assertRaises(frappe.PermissionError, clients.stock_report, frappe._dict(company=self.company))

	def test_billing(self):
		acme = self.customer("_CL Acme")
		_floor, slot, (a, b) = self.floor_with_levels("_CL B")
		frappe.db.set_value("Warehouse", slot.name, "wt_client", acme)
		tea = self.item("_CL Tea", weight_per_unit=2, weight_uom="Kg")
		self.on_day(12, tea, 10, target=a.name)  # before the period: storage, no handling
		self.on_day(8, tea, 4, source=a.name, target=b.name)  # inside the client's area: no handling
		self.on_day(6, tea, 6, source=a.name)  # the first level is empty from that day on
		self.on_day(5, tea, 3, target=b.name)
		start, end = add_days(nowdate(), -10), add_days(nowdate(), -4)
		rate = self.rate(acme)
		# days -10 and -9: one level; -8 and -7: two; -6, -5 and -4: one
		self.assertEqual(
			clients.get_charges(rate.name, start, end), {"storage": 9, "handled_in": 3, "handled_out": 6}
		)
		by_weight = self.rate(acme, storage_basis="Kg per Day")
		# 4 days of 10, 1 of 4, 2 of 7 pieces, 2 kg each
		self.assertEqual(clients.get_charges(by_weight.name, start, end)["storage"], 2 * (40 + 4 + 14))

		name = clients.make_invoice(rate.name, start, end)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assertEqual((invoice.docstatus, invoice.customer, invoice.net_total), (0, acme, 90 + 3 + 12))
		self.assertRaises(frappe.ValidationError, clients.make_invoice, rate.name, end, end)  # billed already
		self.assertRaises(frappe.ValidationError, clients.get_charges, rate.name, start, nowdate())
		self.switch(0, "enable_client_billing")
		self.assertRaises(frappe.PermissionError, clients.get_charges, rate.name, start, end)

	def test_client_window(self):
		acme, other = self.customer("_CL Acme"), self.customer("_CL Other")
		_floor, slot, (a, _b) = self.floor_with_levels("_CL W")
		_floor2, slot2, (c, _d) = self.floor_with_levels("_CL X")
		frappe.db.set_value("Warehouse", slot.name, "wt_client", acme)
		frappe.db.set_value("Warehouse", slot2.name, "wt_client", other)
		tea = self.item("_CL Tea")
		self.receive(tea, a.name, qty=5)
		self.receive(tea, c.name, qty=9)
		link = clients.new_link(acme, self.company)
		key = link["url"].split("#")[1]
		self.assertNotIn(key, frappe.as_json(frappe.get_doc("Client Link", link["name"]).as_dict()))

		frappe.set_user("Guest")
		seen = clients.get_client_window(key)
		self.assertEqual([(r["item_code"], r["qty"]) for r in seen["rows"]], [(tea, 5)])
		self.assertNotIn("places", seen["rows"][0])
		self.assertNotIn(other, frappe.as_json(seen))
		self.assertRaises(frappe.PermissionError, clients.get_client_window, key + "x")
		self.assertRaises(frappe.PermissionError, clients.get_client_window, "")
		frappe.set_user("Administrator")
		self.switch(1, "client_sees_locations")
		self.assertIn(a.name, clients.get_client_window(key)["rows"][0]["places"][0]["place"])

		for change, back in (
			({"disabled": 1}, {"disabled": 0}),
			({"expires_on": add_to_date(now_datetime(), hours=-1)}, {"expires_on": add_days(nowdate(), 5)}),
		):
			frappe.db.set_value("Client Link", link["name"], change)
			self.assertRaises(frappe.PermissionError, clients.get_client_window, key)
			frappe.db.set_value("Client Link", link["name"], back)
		clients.get_client_window(key)
		self.switch(0, "enable_client_window")
		self.assertRaises(frappe.PermissionError, clients.get_client_window, key)
		frappe.set_user(self.user("cl-worker@example.com", "Stock User"))
		self.switch(1, "enable_client_window")
		self.assertRaises(frappe.PermissionError, clients.new_link, acme, self.company)

	def test_lend_and_take_back(self):
		_floor, _slot, (a, b) = self.floor_with_levels("_CL T")
		out = self.wh("_CL Out", None, is_group=0).name
		self.switch(out, "loan_warehouse")
		self.switch(3, "loan_days")
		drill = self.item("_CL Drill", has_serial_no=1)
		self.receive(drill, a.name, serial_no="_CL-D1", use_serial_batch_fields=1)
		acme = self.customer("_CL Acme")

		def where():
			return frappe.db.get_value("Serial No", "_CL-D1", "warehouse")

		loan = tools.lend("_CL-D1", "Customer", acme)
		self.assertEqual(where(), out)
		self.assertRaises(frappe.ValidationError, tools.lend, "_CL-D1", "Customer", acme)
		self.assertEqual(
			[(r.serial_no, r.overdue) for r in tools.get_loans() if r.name == loan], [("_CL-D1", 0)]
		)
		frappe.db.set_value("Tool Loan", loan, "due_on", add_days(nowdate(), -2))
		self.assertEqual(tools.take_back("_CL-D1", b.name), {"name": loan, "late": 2})
		self.assertEqual(where(), b.name)
		self.assertRaises(frappe.ValidationError, tools.take_back, "_CL-D1", b.name)
		self.switch(0, "enable_tool_store")
		self.assertRaises(frappe.PermissionError, tools.lend, "_CL-D1", "Customer", acme)
