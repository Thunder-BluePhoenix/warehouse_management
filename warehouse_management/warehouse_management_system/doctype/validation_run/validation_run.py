# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, now_datetime

from warehouse_management.api import validation
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


class ValidationRun(Document):
	"""A record that this site was tested: what was tested, on which versions, by whom, and with what result."""

	def _require(self):
		settings = settings_for(self.warehouse)
		if not (cint(settings.get("enable_audit_trail")) and cint(settings.get("enable_validation"))):
			frappe.throw(_("Validation runs are not enabled in WMS Settings here."), frappe.PermissionError)
		return settings

	def before_insert(self):
		settings = self._require()
		self.update({"status": "Open", "run_on": None, "versions": None})
		self.set("checks", [])
		for test, expected in validation.by_hand(settings):
			self.append("checks", {"kind": "By Hand", "test": test, "expected": expected})

	def validate(self):
		before = self.get_doc_before_save()
		old = {r.name: r for r in before.checks} if before else {}
		kept = {r.name for r in self.checks}
		for r in self.checks:
			was = old.get(r.name)
			if r.kind == "Automatic":
				same = was and all(r.get(f) == was.get(f) for f in ("test", "expected", "found", "result"))
				if not same and not self.flags.running:
					frappe.throw(_("Row {0}: an automatic test cannot be filled in by hand.").format(r.idx))
			else:
				r.kind = "By Hand"
				if not r.result:
					r.done_by = r.done_on = None
				elif not was or (r.result, r.found or "") != (was.result, was.found or ""):
					r.done_by, r.done_on = frappe.session.user, now_datetime()
				else:
					r.done_by, r.done_on = was.done_by, was.done_on
		if before and not self.flags.running:
			self.update({"run_on": before.run_on, "versions": before.versions})
		if not self.flags.running and any(r.kind == "Automatic" and n not in kept for n, r in old.items()):
			frappe.throw(_("An automatic test cannot be removed. Run the tests again instead."))

	@frappe.whitelist()
	def run_tests(self):
		self.check_permission("write")
		self._require()
		if self.docstatus != 0:
			frappe.throw(_("This run is closed."))
		hand = [r for r in self.checks if r.kind != "Automatic"]
		found = validation.run(self.warehouse)
		self.set("checks", [])
		now = now_datetime()
		for r in found:
			self.append("checks", {**r, "kind": "Automatic", "done_by": frappe.session.user, "done_on": now})
		for r in hand:
			self.append("checks", r)
		for i, r in enumerate(self.checks, 1):  # the rows by hand kept their old number
			r.idx = i
		self.update({"run_on": now, "versions": validation.versions()})
		self.flags.running = True
		self.save()
		self.flags.running = False

	def before_submit(self):
		self._require()
		if not self.run_on:
			frappe.throw(_("Run the automatic tests first."))
		if self.versions != validation.versions():
			frappe.throw(_("The site was updated since the tests ran. Run the automatic tests again."))
		if open_ := [str(r.idx) for r in self.checks if not r.result]:
			frappe.throw(_("These tests have no result yet: {0}.").format(", ".join(open_)))
		failed = any(r.result == "Failed" for r in self.checks)
		if failed and not (self.conclusion or "").strip():
			frappe.throw(_("A test failed: write a conclusion first."))
		self.status = "Failed" if failed else "Passed"

	def on_submit(self):
		self._log(_("Passed") if self.status == "Passed" else _("Failed"))

	def on_cancel(self):
		self.db_set("status", "Cancelled")
		self._log(_("Cancelled"))

	def _log(self, result):
		from warehouse_management.api.audit import record

		record(
			"Validation: {0}".format(result),
			self.doctype,
			self.name,
			self.warehouse,
			[],
			self.flags.wms_signature,
		)
