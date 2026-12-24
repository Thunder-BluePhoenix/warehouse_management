"""The owner's reports, the bank report and the second part of the Health Check. The demo warehouse is the fixture."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

from warehouse_management.api import demo, insights, planning
from warehouse_management.tests import test_insights


class TestPlanning(test_insights.TestInsights):
	def setUp(self):
		super().setUp()
		self.settings.update(
			{
				**{
					f"enable_{f}": 1
					for f in ("space_cost", "space_rent", "forecast", "slotting", "scorecard", "bank_report")
				},
				"rent_per_area": 200,
				"rent_out_per_area": 0,  # then it is the same as the rent paid
				"route_start": f"A101 - {demo.ABBR}",
				"health_more_checks": 1,
				"nearly_empty_percent": 30,
			}
		)
		self.settings.save()
		self.at = frappe._dict(warehouse=self.building)

	def test_cost_of_space(self):
		rows = {r.item_code.split("-")[-1]: r for r in planning.cost_of_space(self.at)}
		_levels, slots = planning.scope(self.at, "enable_space_cost")[0], set()
		area, slot_of = planning.footprints(_levels, self.settings)
		self.assertGreater(rows["GEARBOX"].cost, 0)
		self.assertEqual(rows["GEARBOX"].earned, 0)
		self.assertLess(rows["GEARBOX"].result, 0)
		# every stocked level's share of the floor is paid for once
		stocked = {r.level for r in planning._stock_rows(planning.Shelves(_levels))}
		tiers = {s: list(slot_of.values()).count(s) for s in slot_of.values()}
		slots = sum(area[slot_of[lv]] / tiers[slot_of[lv]] for lv in stocked)
		self.assertAlmostEqual(sum(r.area for r in rows.values()), slots)
		frappe.set_user(self.user("Stock User"))
		self.assertRaises(frappe.PermissionError, planning.cost_of_space, self.at)
		self.assertRaises(frappe.PermissionError, planning.bank_report, self.building)

	def test_space_to_rent(self):
		rows = planning.space_to_rent(self.at)
		self.assertTrue(rows)
		for r in rows:
			self.assertEqual(r.rent, r.area * 200)
			self.assertLess(r.unused, r.slots)
		self.settings.rent_smallest_area = 10000
		self.settings.save()
		self.assertEqual(planning.space_to_rent(self.at), [])

	def test_forecast(self):
		(row,) = planning.forecast(self.at)
		self.assertGreater(row.change, 0)  # the demo's stock all came in the last months
		self.assertEqual(str(row.full_on), add_days(nowdate(), row.days_left))
		self.assertAlmostEqual(row.used, row.qty / row.capacity * 100)

	def test_slotting(self):
		self.settings.route_start = f"C105 - {demo.ABBR}"  # the busy items are now at the far end
		self.settings.save()
		rows = planning.slotting(self.at)
		first = rows[0]
		# not the bearings, although busier: 130 of them fit on no other level
		self.assertEqual((first.item_code, first.warehouse), (demo.PREFIX + "FILTER", f"A102 - {demo.ABBR}"))
		self.assertTrue(all(r.target_metres < r.metres and r.saved > 0 for r in rows))
		self.assertFalse([r for r in rows if r.item_code in r.how])  # never a swap with itself
		used = [r.warehouse for r in rows] + [r.target for r in rows]
		self.assertEqual(len(used), len(set(used)))  # no level is asked to do two things

	def test_bank_report(self):
		data = planning.bank_report(self.building)
		value = sum(
			frappe.get_all(
				"Bin",
				{"warehouse": ["in", list(planning.scope(self.at, "enable_bank_report")[0])]},
				pluck="stock_value",
			)
		)
		self.assertGreaterEqual(data["total"], value)  # the totes on the levels count too
		html = frappe.render_template("warehouse_management/templates/bank_report.html", data)
		self.assertIn("not a certified valuation", html)
		self.assertIn("<rect", html)

	def test_more_health_checks(self):
		self.assertTrue(self.check("nearly_empty")["rows"])
		self.assertEqual(self.check("differences")["count"], 0)
		self.assertIn("rows", self.check("far"))
		self.settings.health_recipients = "boss@example.com"
		self.settings.save()
		with patch("frappe.sendmail") as sendmail:  # a test site has no outgoing email account
			insights.email_health()
		sendmail.assert_called_once()
		self.assertEqual(sendmail.call_args.kwargs["recipients"], ["boss@example.com"])

	def test_off(self):
		self.settings.update({"enable_forecast": 0, "enable_slotting": 0})
		self.settings.save()
		self.assertRaises(frappe.PermissionError, planning.forecast, self.at)
		self.assertRaises(frappe.PermissionError, planning.slotting, self.at)


# only this file's tests, not the ones of the class it borrows its fixture from
for name in [
	n for n in dir(test_insights.TestInsights) if n.startswith("test_") and n not in TestPlanning.__dict__
]:
	setattr(TestPlanning, name, None)
del name
