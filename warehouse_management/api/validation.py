"""The tests of a Validation Run: evidence that this site, with its settings, does what a regulated user counts on.

The automatic tests try what must be refused, on this site itself, and undo everything they did. They post no stock.
Passing them does not make a site compliant: which tests are needed, and whether the results are good enough, is the
customer's to decide."""

import os

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.password import check_password

from warehouse_management.api import audit
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

MODULE = "Warehouse Management System"
PASSED, FAILED, SKIPPED = "Passed", "Failed", "Does Not Apply"


def by_hand(settings):
	"""[(test, what must happen)]: the list in WMS Settings, else the standard one."""
	text = (settings.get("validation_tests") or "").strip()
	if text:
		pairs = [line.partition("|") for line in text.splitlines() if line.strip()]
		return [(test.strip(), expected.strip()) for test, _bar, expected in pairs]
	return [
		(
			_("Receive a batch with an expiry date, put it away with WMS Scan and find it on the map."),
			_("The map and the history show the batch, the quantity and the level."),
		),
		(
			_("Pick and ship an order of that batch."),
			_("The Delivery Note has the batch that was scanned."),
		),
		(
			_("Cancel a stock document."),
			_("A signature is asked for, and the Audit Trail shows the reason."),
		),
		(
			_("Restore the last backup on another server and open the Audit Trail there."),
			_("Check the Chain finds nothing missing, with the same last checksum as at the backup."),
		),
		(
			_("Read the list of users with their roles."),
			_("Everybody has their own login and only the roles they need."),
		),
		(
			_("Scan the labels of ten levels with each kind of scanner in use."),
			_("Every scan names the level it is stuck on."),
		),
	]


def versions():
	apps = [f"{app} {frappe.get_attr(app + '.__version__')}" for app in frappe.get_installed_apps()]
	database = frappe.db.sql("SELECT VERSION()")[0][0]
	return "\n".join([*apps, f"{frappe.db.db_type} {database}"])


def run(warehouse):
	"""[{test, expected, found, result}]"""
	out = []
	for test, expected, check in TESTS:
		result, found = _try(check, warehouse)
		out.append({"test": _(test), "expected": _(expected), "found": found, "result": result})
	return out


def _try(check, warehouse):
	"""Run one test, and undo what it did."""
	messages = list(frappe.local.message_log)
	outcome = None
	point = "wms_validation"
	frappe.db.savepoint(point)
	try:
		outcome = check(warehouse)
	except Exception as e:
		outcome = FAILED, _("The test itself stopped: {0}").format(frappe.utils.strip_html(str(e))[:300])
	finally:
		frappe.db.rollback(save_point=point)
		frappe.local.message_log = messages  # what was refused on purpose is not the user's to read
		frappe.clear_document_cache("WMS Settings", settings_for(warehouse).name)
	return outcome


def _refused(action, kinds=(frappe.ValidationError, frappe.PermissionError)):
	"""The message an action is refused with, or None when it went through."""
	try:
		action()
	except kinds as e:
		return frappe.utils.strip_html(str(e))
	return None


def _verdict(refusal):
	return (PASSED, refusal) if refusal is not None else (FAILED, _("It was allowed."))


# ── the tests ──────────────────────────────────────────────


def _installed(warehouse):
	folder = frappe.get_app_path("warehouse_management", "warehouse_management_system", "doctype")
	files = {d for d in os.listdir(folder) if os.path.exists(os.path.join(folder, d, f"{d}.json"))}
	there = {frappe.scrub(d) for d in frappe.get_all("DocType", {"module": MODULE}, pluck="name")}
	if missing := sorted(files - there):
		return FAILED, _("Missing: {0}").format(", ".join(missing))
	return PASSED, _("{0} of {0}").format(len(files))


def _scheduler(warehouse):
	from frappe.utils.scheduler import is_scheduler_inactive

	if is_scheduler_inactive(verbose=False):
		return FAILED, _("The scheduler is off.")
	return PASSED, _("The scheduler is on.")


def _password_rules(warehouse):
	if cint(frappe.db.get_single_value("System Settings", "enable_password_policy")):
		return PASSED, _("Weak passwords are refused.")
	return FAILED, _("Enable Password Policy is off in System Settings.")


def _wrong_password(warehouse):
	def attempt():
		check_password(frappe.session.user, frappe.generate_hash(length=20), delete_tracker_cache=False)

	return _verdict(_refused(attempt, frappe.AuthenticationError))


def _entry():
	return frappe.get_doc(audit.ENTRY, audit.record("Test", "Validation Run", "test"))


def _no_change(warehouse):
	entry = _entry()
	entry.reason = "changed"
	return _verdict(_refused(lambda: entry.save(ignore_permissions=True)))


def _no_delete(warehouse):
	name = _entry().name
	return _verdict(
		_refused(lambda: frappe.delete_doc(audit.ENTRY, name, force=True, ignore_permissions=True))
	)


def _chain(warehouse):
	state = audit.verify()
	if state["ok"]:
		return PASSED, _("{0} entries. Last checksum: {1}").format(state["entries"], state["last"] or "-")
	return FAILED, state["broken"]


def _setting_is_recorded(warehouse):
	doc = frappe.get_doc("WMS Settings", settings_for(warehouse).name)
	old = cint(doc.hold_minutes)
	doc.hold_minutes = old + 1
	doc.save(ignore_permissions=True)
	last = frappe.get_all(
		audit.ENTRY,
		{"document_type": "WMS Settings", "document": doc.name, "seq": 0},
		pluck="changes",
		order_by="creation desc",
		limit=1,
	)
	for what, before, after in frappe.parse_json(last[0]) if last else []:
		if (before, after) == (str(old), str(old + 1)):
			return PASSED, f"{what}: {before} → {after}"
	return FAILED, _("No entry with the old and the new value.")


def _own_count(warehouse):
	found = frappe.db.sql(
		"""
		SELECT w.name, w.company FROM `tabWarehouse` w
		JOIN `tabWarehouse` top ON top.name = %s AND w.lft >= top.lft AND w.rgt <= top.rgt
		JOIN `tabBin` b ON b.warehouse = w.name AND b.actual_qty > 0
		WHERE w.wt_warehouse_type = 'Level' AND w.disabled = 0 LIMIT 1
	""",
		warehouse,
		as_dict=True,
	)
	if not found:
		return SKIPPED, _("There is no stock on a level below {0}.").format(warehouse)
	level = found[0]
	count = frappe.get_doc(doctype="Cycle Count", company=level.company, location=level.name)
	count.flags.ignore_permissions = True
	count.insert()
	count.mark_uncounted_as_zero()
	count.send_for_approval()
	refusal = _refused(count.submit)
	if refusal == _("The count must be approved by someone other than the counter."):
		return PASSED, refusal
	return FAILED, refusal or _("It was allowed.")


TESTS = (
	("Compare the documents of the app with its files.", "All of them are installed.", _installed),
	("Look at the scheduler.", "It is on: holds, bookings and emails depend on it.", _scheduler),
	("Look at the password rules.", "Weak passwords are refused.", _password_rules),
	("Sign with a wrong password.", "It is refused.", _wrong_password),
	("Change an entry of the audit trail.", "It is refused, also for a System Manager.", _no_change),
	("Delete an entry of the audit trail.", "It is refused, also for a System Manager.", _no_delete),
	("Go through the whole audit trail.", "No entry is missing or was changed.", _chain),
	("Change a setting.", "The audit trail has the old and the new value.", _setting_is_recorded),
	("Approve a count as the person who counted.", "It is refused.", _own_count),
)
