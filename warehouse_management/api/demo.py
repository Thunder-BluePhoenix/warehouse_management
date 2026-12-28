"""The demo: a small rack hall with stock that shows every feature, and a store that is filled from it. It lives in its own company, so the
site's own stock, accounts and settings are never touched, and removing it removes that company only."""

import random
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import add_days, cint, nowdate

from warehouse_management.api import demo_shop
from warehouse_management.api.warehouse_3d import _create_locations, _location_plan
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for

COMPANY, ABBR = "WMS Demo", "WMSD"
PREFIX = "WMS-DEMO-"

# item: (name, rate, kg per unit, has batches)
ITEMS = {
	"BEARING": ("Ball Bearing 6204", 180, 0.1, 0),
	"FILTER": ("Oil Filter", 320, 0.4, 0),
	"BELT": ("Timing Belt", 850, 0.3, 0),
	"MOTOR": ("Electric Motor 5 HP", 14500, 40, 0),
	"DRIVE": ("Servo Drive", 45000, 6, 0),
	"GEARBOX": ("Gearbox, old model", 28000, 35, 0),
	"GREASE": ("Bearing Grease 1 kg", 420, 1, 1),
	"SEALANT": ("Silicone Sealant", 260, 0.3, 1),
}
# (item, level, qty, days ago, batch expiry in days from today)
STOCK = [
	("BEARING", "A101", 130, 25, None),  # over its capacity of 100
	("FILTER", "A102", 60, 20, None),
	("BELT", "A103", 45, 15, None),
	("FILTER", "A201", 80, 40, None),
	("BEARING", "A202", 30, 50, None),
	("MOTOR", "B101", 15, 30, None),  # 600 kg on a 500 kg level
	("MOTOR", "B302", 8, 35, None),  # 320 kg on the third level: heavy and high
	("GREASE", "B102", 40, 60, -5),
	("GREASE", "B103", 50, 10, 20),
	("SEALANT", "B202", 70, 12, 200),
	("DRIVE", "C105", 20, 120, None),  # valuable and idle
	("GEARBOX", "C104", 12, 150, None),
	("GEARBOX", "C205", 6, 140, None),
	("BELT", "C101", 90, 70, None),
	("BELT", "Goods In", 60, 2, None),  # goods that just arrived, to practise putting away
]
# (level, problem, what is wrong)
PROBLEMS = [
	("B302", "Broken rack", "Beam on the left is bent"),
	("A104", "Blocked aisle", "Pallet left in front of the rack"),
]
# (item, tote number, qty, days ago) and where the totes stand
TOTES = {1: "C103", 2: "C203"}
IN_TOTES = [("BELT", 1, 20, 18), ("FILTER", 2, 25, 22)]
# (item, level, qty out, days ago): what makes the front of the hall busy
PICKS = [("BEARING", "A101", 1, d) for d in range(2, 18, 2)]
PICKS += [("FILTER", "A102", 2, d) for d in (1, 4, 7, 10)] + [("BELT", "A103", 3, d) for d in (3, 9)]
# (item, level, refill at, fill up to): two levels that ran low, and one empty level for a batch item
REFILLS = [("BELT", "A103", 40, 80), ("FILTER", "A102", 60, 100), ("GREASE", "B104", 5, 30)]
# customer: [(item, level the order names, qty)]; three open orders that share items, to pick as one wave
ORDERS = {
	"North Traders": [("BEARING", "A101", 5), ("FILTER", "A102", 2)],
	"South Motors": [("BEARING", "A101", 3), ("BELT", "A103", 4)],
	"East Spares": [("FILTER", "A102", 6), ("DRIVE", "C105", 1)],
}


@contextmanager
def _full_rights():
	"""System Managers only. The demo spans doctypes that role has no rights on by itself (Item, Stock Entry, deleting
	WMS Settings), so past the check its own fixed records are written as Administrator."""
	_guard()
	user = frappe.session.user
	frappe.session.user = "Administrator"
	try:
		yield user
	finally:
		frappe.session.user = user


def _guard():
	frappe.only_for("System Manager")
	if not cint(settings_for().get("enable_demo_warehouse")):
		frappe.throw(_("Enable the Demo Warehouse in the default WMS Settings first."))


@frappe.whitelist(methods=["POST"])
def create_demo():
	"""Build the demo company, its rack hall, items and stock. Returns the building to open."""
	with _full_rights() as user:
		if frappe.db.exists("Company", COMPANY):
			frappe.throw(_("The demo warehouse is already there. Remove it first to start again."))
		frappe.flags.mute_messages = True  # the overfull and overloaded levels are meant to be so
		try:
			building = _layout(_company())
			_stock()
			_orders()
			_problems(user)
			demo_shop.build(COMPANY, _root(), PREFIX, _hsn(), _group())
		finally:
			frappe.flags.mute_messages = False
	return {
		"warehouse": building,
		"company": COMPANY,
		"batches": cint(frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item")),
	}


def _company():
	like = frappe.db.get_value(
		"Company",
		frappe.db.get_single_value("Global Defaults", "default_company")
		or frappe.db.get_value("Company", {}, "name"),
		["default_currency", "country"],
		as_dict=True,
	)
	if not like:
		frappe.throw(_("Set up your company first."))
	frappe.get_doc(
		doctype="Company",
		company_name=COMPANY,
		abbr=ABBR,
		default_currency=like.default_currency,
		country=like.country,
		enable_perpetual_inventory=0,  # stock only: no accounting entries
	).insert()
	return COMPANY


def _layout(company):
	root = _root()
	settings = frappe.get_doc(
		doctype="WMS Settings",
		settings_name=COMPANY,
		enable_color_by=1,
		enable_money_view=1,
		enable_safety_view=1,
		enable_traffic_view=1,
		enable_idle_view=1,
		enable_expiry_view=1,
		enable_health_check=1,
		enable_replenishment=1,
		enable_wave_picking=1,
		enable_item_history=1,
		enable_map_moves=1,
		enable_count_view=1,
		enable_count_suggestions=1,
		enable_scan_to_see=1,
		enable_problem_pins=1,
		enable_damage_photos=1,
		enable_zone_owners=1,
		enable_wall_screen=1,
		enable_sellable_view=1,
		enable_best_spot=1,
		enable_bookings=1,
		enable_tidy_up=1,
		enable_danger_check=1,
		enable_walking_route=1,
		enable_task_queue=1,
		enable_replay=1,
		enable_layout_trial=1,
		enable_fit_check=1,
		enable_dock_appointments=1,
		enable_loading_plan=1,
		enable_client_stock=1,
		enable_space_cost=1,
		enable_space_rent=1,
		enable_forecast=1,
		enable_slotting=1,
		enable_scorecard=1,
		enable_bank_report=1,
	).insert()

	def make(name, role, parent):
		return frappe.get_doc(
			doctype="Warehouse",
			warehouse_name=name,
			company=company,
			parent_warehouse=parent,
			is_group=1,
			wt_warehouse_type=role,
			custom_wms_settings=settings.name if role == "Building" else None,
		).insert()

	building = make("Demo Building", "Building", root)
	hall = make("Rack Hall", "Floor", building.name)
	plan = _location_plan("A-C", 3, 5, "{bay}{tier}{row:02d}", "{bay}-{row:02d}")
	_create_locations(hall.name, company, plan, "Nos", 100)
	settings.update({"rent_per_area": 400, "rent_out_per_area": 600, "route_start": _level("A-01")})
	settings.save()  # what the owner reports count with
	heavy = frappe.get_doc("Warehouse", _level("B101"))
	heavy.update({"wt_max_weight_kg": 500, "wt_weight_limit_action": "Warn"})
	heavy.save()
	frappe.get_doc(
		doctype="Warehouse", warehouse_name="Goods In", company=company, parent_warehouse=root
	).insert()
	for number, level in TOTES.items():
		frappe.get_doc(
			doctype="Storage Bin",
			bin_id=_tote(number),
			bin_type="Tote",
			company=company,
			location=_level(level),
		).insert()
	return building.name


def _root():
	return frappe.db.get_value(
		"Warehouse", {"company": COMPANY, "is_group": 1, "parent_warehouse": ["in", ["", None]]}
	)


def _group():
	return frappe.db.get_value("Item Group", {"is_group": 0}, "name")


def _hsn():
	"""India Compliance insists on a tax code; any machinery code will do for a demo."""
	return frappe.get_meta("Item").has_field("gst_hsn_code") and frappe.db.get_value(
		"GST HSN Code", {"name": ["like", "84______"]}, "name"
	)


def _tote(number):
	return f"{PREFIX}TOTE-{number}"


def _level(name):
	return f"{name} - {ABBR}"


def _stock():
	group = _group()
	batches = cint(frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item"))
	hsn = _hsn()
	for code, (name, rate, kg, batched) in ITEMS.items():
		item = frappe.get_doc(
			doctype="Item",
			item_code=PREFIX + code,
			item_name=name,
			item_group=group,
			stock_uom="Nos",
			is_stock_item=1,
			valuation_rate=rate,
			weight_per_unit=kg,
			weight_uom="Kg",
			has_batch_no=batched and batches,
			has_expiry_date=batched and batches,
		)
		item.flags.ignore_mandatory = True
		if hsn:
			item.gst_hsn_code = hsn
		item.insert()
	for code, level, qty, ago, expiry in STOCK:
		batch = None
		if expiry is not None and batches:
			batch = frappe.get_doc(
				doctype="Batch",
				item=PREFIX + code,
				batch_id=f"{PREFIX}{code}-{level}",
				manufacturing_date=add_days(nowdate(), min(-ago, expiry) - 180),
				expiry_date=add_days(nowdate(), expiry),
			).insert()
			batch = batch.name
		_entry("Material Receipt", "t_warehouse", code, level, qty, ago, batch)
	for code, number, qty, ago in IN_TOTES:
		_entry("Material Receipt", "t_warehouse", code, _tote(number), qty, ago)
	for code, level, qty, ago in PICKS:
		_entry("Material Issue", "s_warehouse", code, level, qty, ago)
	for code, level, low, high in REFILLS:
		frappe.get_doc(
			doctype="Refill Rule",
			item_code=PREFIX + code,
			warehouse=_level(level),
			min_qty=low,
			max_qty=high,
		).insert()


def _customer(name):
	return f"{PREFIX}{name}"


def _orders():
	leaf = {"is_group": 0}
	for days, (name, lines) in enumerate(ORDERS.items(), start=1):
		customer = frappe.get_doc(
			doctype="Customer",
			customer_name=_customer(name),
			customer_group=frappe.db.get_value("Customer Group", leaf, "name"),
			territory=frappe.db.get_value("Territory", leaf, "name"),
		)
		customer.flags.ignore_mandatory = True
		customer.insert()
		order = frappe.get_doc(
			doctype="Sales Order",
			company=COMPANY,
			customer=customer.name,
			transaction_date=nowdate(),
			delivery_date=add_days(nowdate(), days),
			items=[
				{
					"item_code": PREFIX + code,
					"warehouse": _level(level),
					"qty": qty,
					"rate": ITEMS[code][1] * 1.3,
				}
				for code, level, qty in lines
			],
		)
		order.insert()
		order.submit()


def _problems(owner):
	"""Two pins on the map, and somebody responsible for the hall."""
	from warehouse_management.api.problems import report

	frappe.db.set_value("Warehouse", _level("Rack Hall"), "wt_responsible", owner)
	for level, problem, text in PROBLEMS:
		report(problem, _level(level), text)


def _entry(purpose, side, code, level, qty, ago, batch=None):
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"stock_entry_type": purpose,
			"purpose": purpose,
			"company": COMPANY,
			"set_posting_time": 1,
			"posting_date": add_days(nowdate(), -ago),
			"posting_time": "10:00:00",
		}
	)
	row = {"item_code": PREFIX + code, "qty": qty, side: _level(level), "basic_rate": ITEMS[code][1]}
	if batch:
		row.update(batch_no=batch, use_serial_batch_fields=1)
	entry.append("items", row)
	entry.insert()
	entry.submit()


@frappe.whitelist(methods=["POST"])
def remove_demo():
	"""Delete the demo company with everything in it, then its items, batches and settings."""
	from erpnext.setup.demo import create_transaction_deletion_record

	with _full_rights():
		if not frappe.db.exists("Company", COMPANY):
			frappe.throw(_("There is no demo warehouse to remove."))
		totes = frappe.get_all("Storage Bin", {"company": COMPANY}, pluck="name")
		notes = frappe.get_all("Delivery Note", {"company": COMPANY}, pluck="name")
		slips = frappe.get_all("Packing Slip", {"delivery_note": ["in", notes or [""]]}, pluck="name")
		frappe.db.delete(
			"Packing Slip Item", {"parent": ["in", slips or [""]]}
		)  # these name no company either
		frappe.db.delete("Packing Slip", {"name": ["in", slips or [""]]})
		for problem in frappe.get_all("Warehouse Problem", {"company": COMPANY}, pluck="name"):
			frappe.delete_doc("Warehouse Problem", problem)  # with its photos and assignments
		places = frappe.get_all("Warehouse", {"company": COMPANY}, pluck="name")
		for doctype, field in (
			("Warehouse Task", "location"),
			("Safety Point", "beside"),
			("Shelf Check", "warehouse"),
		):  # nor do these
			frappe.db.delete(doctype, {field: ["in", places or [""]]})
		# the company takes its warehouses along without their child rows
		frappe.db.delete("Warehouse UOM Capacity", {"parent": ["in", places or [""]]})
		create_transaction_deletion_record(COMPANY)
		frappe.db.delete(
			"Storage Bin Movement", {"storage_bin": ["in", totes or [""]]}
		)  # it names no company
		frappe.delete_doc("Company", COMPANY)
		codes = [PREFIX + code for code in ITEMS] + demo_shop.item_names(PREFIX)
		there = set(frappe.get_all("Item", {"name": ["in", codes]}, pluck="name"))
		items = [code for code in codes if code in there]  # variants go before their template
		for batch in frappe.get_all("Batch", {"item": ["in", items or [""]]}, pluck="name"):
			frappe.delete_doc("Batch", batch)
		for item in items:
			frappe.delete_doc("Item", item)
		for name in frappe.get_all(
			"Customer",
			{"name": ["in", [_customer(name) for name in (*ORDERS, demo_shop.WALK_IN)]]},
			pluck="name",
		):
			frappe.delete_doc("Customer", name)
		for name in (COMPANY, demo_shop.STORE, demo_shop.MARKET, demo_shop.HOME):
			frappe.delete_doc("WMS Settings", name, ignore_missing=True)
		for name in (demo_shop.SIZE, demo_shop.COLOUR, demo_shop.STORAGE):
			frappe.delete_doc("Item Attribute", name, ignore_missing=True)
	return {"removed": True}


@frappe.whitelist(methods=["POST"])
def demo_sale():
	"""A customer buys something at one of the demo store's tills, to show the shelves light up."""
	with _full_rights():
		if not frappe.db.exists("Company", COMPANY):
			frappe.throw(_("There is no demo warehouse. Create it first."))
		tills = [_level(till) for _n, till, _z in demo_shop.FLOORS.values()]
		stock = frappe.get_all(
			"Bin", {"warehouse": ["in", tills], "actual_qty": [">", 3]}, ["item_code", "warehouse"]
		)
		if not stock:
			frappe.throw(_("The demo store is sold out. Remove the demo and create it again."))
		till = random.choice(stock).warehouse
		mine = [b.item_code.removeprefix(PREFIX) for b in stock if b.warehouse == till]
		lines = [(code, random.randint(1, 3)) for code in random.sample(mine, min(3, len(mine)))]
		demo_shop.sell(COMPANY, PREFIX, till, lines)
	return ", ".join(
		f"{frappe.get_cached_value('Item', PREFIX + code, 'item_name')} \u00d7 {qty}" for code, qty in lines
	)


@frappe.whitelist()
def demo_exists():
	frappe.only_for("System Manager")
	return bool(frappe.db.exists("Company", COMPANY))
