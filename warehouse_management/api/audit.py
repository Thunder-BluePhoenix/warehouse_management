"""The audit trail: who did what, when, on which document, with what in it, and why.

Every entry carries a checksum made from itself and the entry before it, so one that is changed or removed later breaks
the chain (`verify`). Entries are written in the transaction of the change itself: no record, no change. Off until Enable
Audit Trail is ticked in the WMS Settings a warehouse follows; a document is recorded when one of its warehouses has it on.

A signature is the user's own password again, with a reason. It is asked for in the form (public/js/audit.js) and checked
here, so an action that needs one is refused wherever it comes from."""

import hashlib
import json
from functools import partial

import frappe
from frappe import _
from frappe.auth import get_login_attempt_tracker
from frappe.model.naming import getseries
from frappe.utils import cint, cstr, flt, now_datetime
from frappe.utils.password import check_password

from warehouse_management.api.insights import _where_enabled

ENTRY = "WMS Audit Entry"
SERIES = "WMS-AUDIT-"
SIGN_SECONDS = 60  # a signature is good for one action, within this time
VOUCHERS = (
	"Stock Entry",
	"Purchase Receipt",
	"Purchase Invoice",
	"Delivery Note",
	"Sales Invoice",
	"Stock Reconciliation",
)
SIGNED = (*VOUCHERS, "Cycle Count", "Gate Entry", "Validation Run")
SEALED = (
	"seq",
	"at",
	"user",
	"action",
	"document_type",
	"document",
	"warehouse",
	"reason",
	"signed",
	"changes",
)


# ── what is recorded ───────────────────────────────────────


def is_on(warehouses):
	"""Is the audit trail on for one of these warehouses?"""
	if not frappe.db.get_value("WMS Settings", {"enable_audit_trail": 1}):
		return False
	return bool(
		_where_enabled([w for w in set(warehouses) if w], lambda s: cint(s.get("enable_audit_trail")))
	)


def _places(doc):
	if doc.doctype == "Warehouse":
		return [w for w in (doc.name, doc.parent_warehouse) if w]
	places = [doc.get(f) for f in ("location", "from_location", "to_location", "warehouse")]
	for table in ("items", "packed_items"):
		for r in doc.get(table) or []:
			places += [r.get(f) for f in ("s_warehouse", "t_warehouse", "warehouse", "rejected_warehouse")]
	return [p for p in dict.fromkeys(places) if p]


def _lines(doc):
	"""What a stock document or a count holds, line by line."""
	out = []
	for r in doc.get("items") or []:
		line = {"item": r.item_code}
		for key, fields in (
			("qty", ("transfer_qty", "stock_qty", "counted_qty", "qty")),
			("expected", ("expected_qty",)),
			("from", ("s_warehouse",)),
			("to", ("t_warehouse", "warehouse")),
			("batch", ("batch_no",)),
			("serials", ("serial_no", "counted_serials")),
			("bundle", ("serial_and_batch_bundle",)),
		):
			value = next((r.get(f) for f in fields if r.get(f) not in (None, "")), None)
			if value is not None:
				line[key] = value
		if doc.doctype == "Delivery Note":
			line["from"] = line.pop("to", None)
		out.append(line)
	return out


def _difference(old, new):
	"""[[what, old, new]] between two versions of a document; passwords are only said to have changed."""
	from frappe.core.doctype.version.version import get_diff

	diff = get_diff(old, new) or {}
	meta = new.meta
	out = []
	for field, before, after in diff.get("changed", []):
		df = meta.get_field(field)
		if df and df.fieldtype == "Password":
			before, after = "***", "***"
		out.append([df.label if df and df.label else field, cstr(before), cstr(after)])
	for table, rows, side in (("added", diff.get("added"), 2), ("removed", diff.get("removed"), 1)):
		for field, row in rows or []:
			line = [meta.get_label(field) + f" ({table})", "", ""]
			line[side] = ", ".join(
				f"{k}: {v}"
				for k, v in row.items()
				if v not in (None, "", 0)
				and k not in frappe.model.default_fields + frappe.model.child_table_fields + ("doctype",)
			)
			out.append(line)
	for field, index, _name, changed in diff.get("row_changed", []):
		child = frappe.get_meta(meta.get_field(field).options)
		out += [
			[f"{meta.get_label(field)} {index + 1}: {child.get_label(f)}", cstr(a), cstr(b)]
			for f, a, b in changed
		]
	return out


def on_submit(doc, method=None):
	if doc.doctype in ("Purchase Invoice", "Sales Invoice") and not doc.get("update_stock"):
		return
	_record_if_on(doc, "Approved" if doc.doctype == "Cycle Count" else "Submitted", _lines(doc))


def on_cancel(doc, method=None):
	if doc.doctype in ("Purchase Invoice", "Sales Invoice") and not doc.get("update_stock"):
		return
	_record_if_on(doc, "Cancelled", _lines(doc))


def after_insert(doc, method=None):
	"""A tote move is done the moment it is made; a place, a batch and the settings are recorded from their start."""
	if doc.doctype == "Storage Bin Movement":
		changes = [
			["Location", cstr(doc.from_location), cstr(doc.to_location)],
			["Tote", "", doc.storage_bin],
		]
	else:
		changes = []
	_record_if_on(doc, "Moved" if doc.doctype == "Storage Bin Movement" else "Created", changes)


def on_update(doc, method=None):
	before = doc.get_doc_before_save()
	if not before:
		return
	if doc.doctype == "Cycle Count":
		if doc.docstatus == 0 and before.status != doc.status:
			sent = doc.status == "Pending Approval"
			_record_if_on(doc, "Sent for approval" if sent else "Rejected", _lines(doc) if sent else [])
		return
	if changes := _difference(before, doc):
		_record_if_on(doc, "Changed", changes, before)


def on_trash(doc, method=None):
	_record_if_on(doc, "Deleted", [])


def _record_if_on(doc, action, changes, before=None):
	places = _places(doc)
	if doc.doctype == "WMS Settings":  # also the change that switches the trail off
		on = cint(doc.get("enable_audit_trail")) or (before and cint(before.get("enable_audit_trail")))
	elif doc.doctype == "Batch":  # it belongs to no warehouse
		on = bool(frappe.db.get_value("WMS Settings", {"enable_audit_trail": 1}))
	else:
		on = is_on(places)
	if on:
		record(action, doc.doctype, doc.name, places[0] if places else None, changes, doc.flags.wms_signature)


def record(action, document_type, document, warehouse=None, changes=None, signature=None):
	entry = frappe.new_doc(ENTRY)
	entry.update(
		{
			"at": now_datetime(),
			"user": frappe.session.user,
			"action": action,
			"document_type": document_type,
			"document": document,
			"warehouse": warehouse,
			"changes": json.dumps(changes or [], ensure_ascii=False, default=str),
			"reason": (signature or {}).get("reason"),
			"signed": cint(bool(signature)),
			"seq": 0,
		}
	)
	entry.flags.by_the_trail = True
	entry.insert(ignore_permissions=True)
	# the chain is one for the whole site: its lock is taken last, right before the commit, and held for a moment only.
	# An entry that is rolled back to a savepoint is gone by then and is passed over.
	frappe.db.before_commit.add(partial(_seal, entry.name))
	return entry.name


# ── the chain ──────────────────────────────────────────────


def checksum(row, previous):
	parts = [previous, *(cstr(row.get(f)) for f in SEALED)]
	return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _seal(name):
	row = frappe.db.sql("SELECT * FROM `tabWMS Audit Entry` WHERE name = %s", name, as_dict=True)
	if not row or row[0].seq:
		return
	row = row[0]
	row.seq = cint(getseries(SERIES, 10))  # locks the counter until the commit
	last = frappe.db.sql(
		"SELECT checksum FROM `tabWMS Audit Entry` WHERE seq = %s LOCK IN SHARE MODE", row.seq - 1
	)
	previous = last[0][0] if last and row.seq > 1 else ""  # seq 0 is an entry that is not sealed yet
	frappe.db.sql(
		"UPDATE `tabWMS Audit Entry` SET seq = %s, previous = %s, checksum = %s WHERE name = %s",
		(row.seq, previous, checksum(row, previous), name),
	)


@frappe.whitelist()
def verify():
	"""Go through the whole chain. {ok, entries, broken: what is wrong and where, last: the last checksum}"""
	frappe.has_permission(ENTRY, "read", throw=True)
	previous, seq, broken = "", 0, None
	while not broken:
		rows = frappe.db.sql(
			"SELECT * FROM `tabWMS Audit Entry` WHERE seq > %s ORDER BY seq LIMIT 2000",
			seq,
			as_dict=True,
		)
		if not rows:
			break
		for r in rows:
			if r.seq != seq + 1:
				broken = _("Entry {0} is missing.").format(seq + 1)
			elif r.previous != previous or r.checksum != checksum(r, previous):
				broken = _("Entry {0} was changed after it was written.").format(r.seq)
			if broken:
				break
			seq, previous = r.seq, r.checksum
	if not broken:
		made = frappe.db.sql("SELECT current FROM `tabSeries` WHERE name = %s", SERIES)
		if made and cint(made[0][0]) > seq:
			broken = _("The entries after {0} are missing.").format(seq)
		elif frappe.db.sql("SELECT 1 FROM `tabWMS Audit Entry` WHERE seq = 0 LIMIT 1"):
			broken = _("There is an entry outside the chain.")
	return {"ok": not broken, "entries": seq, "broken": broken, "last": previous}


# ── signatures ─────────────────────────────────────────────


def needs(doc, action):
	"""Must this action on this document be signed?"""
	if doc.doctype not in SIGNED or not frappe.db.get_value("WMS Settings", {"enable_audit_trail": 1}):
		return False
	if doc.doctype == "Validation Run":
		return action == "submit"
	if action == "cancel":
		return _asks(_places(doc), "sign_cancel")
	if doc.doctype == "Cycle Count":
		return _asks([doc.location], "sign_counts")
	if doc.doctype == "Stock Entry":
		from warehouse_management.api.quarantine import released_from

		return _asks(released_from(doc), "sign_release")
	return False


def _asks(warehouses, field):
	return bool(
		_where_enabled(list(warehouses), lambda s: cint(s.get("enable_audit_trail")) and cint(s.get(field)))
	)


def _key(doctype, name, action):
	return f"wms_signature:{frappe.session.user}:{doctype}:{name}:{action}"


@frappe.whitelist()
def needs_signature(doctype: str, name: str, action: str):
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	return needs(doc, action)


@frappe.whitelist(methods=["POST"])
def sign(doctype: str, name: str, action: str, reason: str, password: str):
	"""The user signs one action, with their own password. The action itself has to follow within a minute."""
	if doctype not in SIGNED or action not in ("submit", "cancel"):
		frappe.throw(_("This cannot be signed."))
	doc = frappe.get_doc(doctype, name)
	doc.check_permission(action)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give a reason."))
	user = frappe.session.user
	tracker = get_login_attempt_tracker(user)  # wrong passwords count as failed logins
	try:
		check_password(user, password, delete_tracker_cache=False)
	except frappe.AuthenticationError:
		tracker.add_failure_attempt()
		frappe.throw(_("That is not your password. Nothing was signed."), title=_("Not signed"))
	tracker.add_success_attempt()
	frappe.cache.set_value(_key(doctype, name, action), {"reason": reason}, expires_in_sec=SIGN_SECONDS)


def before_submit(doc, method=None):
	_check_signature(doc, "submit")


def before_cancel(doc, method=None):
	_check_signature(doc, "cancel")


def _check_signature(doc, action):
	if doc.doctype not in SIGNED or not doc.name:
		return
	key = _key(doc.doctype, doc.name, action)
	signature = frappe.cache.get_value(key)
	if signature:
		frappe.cache.delete_value(key)
		doc.flags.wms_signature = signature
	# a document that a signed one submits or cancels by itself gets the flag from it (a count's reconciliation)
	if not doc.flags.wms_signature and needs(doc, action):
		frappe.throw(
			_(
				"This {0} needs your signature. It is asked for only when you open {1} and press {2} there."
			).format(_(doc.doctype), doc.name, _("Submit") if action == "submit" else _("Cancel")),
			title=_("Signature needed"),
		)


# ── the report ─────────────────────────────────────────────


def entries(filters):
	"""Rows of the Audit Trail report, the newest first."""
	frappe.has_permission(ENTRY, "read", throw=True)
	where = {}
	for field in ("user", "document_type", "document", "action"):
		if filters.get(field):
			where[field] = filters[field]
	if filters.get("from_date") or filters.get("to_date"):
		where["at"] = [
			"between",
			[filters.get("from_date") or "2000-01-01", filters.get("to_date") or now_datetime().date()],
		]
	if filters.get("text"):
		where["changes"] = ["like", f"%{filters['text']}%"]
	rows = frappe.get_all(
		ENTRY,
		filters=where,
		fields=["name", *SEALED],
		order_by="at desc, name desc",
		limit=2000,
	)
	for r in rows:
		r.what = "\n".join(say(c) for c in json.loads(r.changes or "[]"))
		r.signed = _("Yes") if r.signed else ""
	return rows


def say(change):
	"""One change, or one line of a stock document, in words."""
	if isinstance(change, list):
		what, before, after = change
		return f"{what}: {before or '-'} → {after or '-'}"
	line = f"{flt(change.get('qty')):g} x {change.get('item')}"
	if change.get("expected") is not None:
		line += _(" (expected {0})").format(f"{flt(change['expected']):g}")
	places = [change.get("from"), change.get("to")]
	if any(places):
		line += (
			": " + " → ".join(p or "-" for p in places) if all(places) else ": " + next(filter(None, places))
		)
	for key in ("batch", "serials", "bundle"):
		if change.get(key):
			line += ", " + ", ".join(cstr(change[key]).split())
	return line
