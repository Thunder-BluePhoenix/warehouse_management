"""The demo store beside the demo warehouse: a food hall, two floors of clothes, one of everything else (phones, rings,
medicine, tools, sofas, books) and a basement, with tills that sell.
Made, and removed, together with the demo company (api/demo.py), which checks who may do so."""

import random

import frappe
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

STORE, MARKET, HOME = "WMS Demo Store", "WMS Demo Market", "WMS Demo Electronics"  # their WMS Settings
SIZE, COLOUR, STORAGE = "Demo Size", "Demo Colour", "Demo Storage"
SIZES = ("S", "M", "L", "XL")
STORAGES = {"128": "128 GB", "256": "256 GB", "512": "512 GB"}
TEMPLATES = {
	"KURTI": ("Cotton Kurti", SIZE),
	"SHIRT": ("Formal Shirt", SIZE),
	"PHONE": ("Smart Phone", STORAGE),
}
WALK_IN = "Walk-in"
STOLEN = "WATCH"  # sold every day, then no more: what the theft watch points at

# floor: (number, its till's stock, [(department, colour, [(slot, fixture, x, y, length, breadth, [levels])])])
# a level is a list of items; the figure is how much of its maximum is on it now
FOOD = [
	(
		"Fruit and Vegetables",
		"#65a30d",
		[
			("Fruit", "Fruit Stand", 0, 1, 4.2, 1.6, [["APPLE"], ["BANANA"], ["MANGO"]]),
			("Vegetables", "Fruit Stand", 0, 4.2, 4.2, 1.6, [["TOMATO"], ["SPINACH"], ["CARROT"]]),
		],
	),
	(
		"Chilled",
		"#0284c7",
		[
			("Dairy", "Fridge", 6, 0, 5, 0.9, [["MILK"], ["CURD", "BUTTER"], ["CHEESE"]]),
			("Cold Drinks", "Fridge", 11.6, 0, 5, 0.9, [["WATER"], ["COLA", "LEMONADE"], ["JUICE"]]),
		],
	),
	(
		"Groceries",
		"#d97706",
		[
			(
				"Snacks",
				"Shelf",
				6,
				3,
				10.6,
				1.2,
				[["CHIPS", "NUTS"], ["BISCUIT", "CHIPS"], ["CHOCO", "NUTS"], ["BISCUIT"]],
			),
			(
				"Staples",
				"Shelf",
				6,
				5.8,
				10.6,
				1.2,
				[["RICE"], ["FLOUR", "SUGAR"], ["PULSES", "OIL"], ["SPICES", "PASTA"]],
			),
			(
				"Home Care",
				"Shelf",
				6,
				8.6,
				10.6,
				1.2,
				[["SOAP", "DETERG"], ["SHAMPOO", "SOAP"], ["TISSUE"], ["SHAMPOO"]],
			),
		],
	),
	(
		"Bakery",
		"#b45309",
		[
			("Bread", "Table", 18.6, 1, 3, 1.8, [["BREAD"], ["BUNS"]]),
			("Cakes", "Table", 18.6, 4.4, 3, 1.8, [["CAKE"]]),
		],
	),
	(
		"Checkout",
		"#475569",
		[(f"Till {n}", "Till", 6 + 3.4 * i, 11.6, 2.2, 1.2, []) for i, n in enumerate((1, 2, 3))],
	),
	(None, None, [("Welcome", "Entrance", 0.2, 12, 3.4, 1, [])]),
]


def _rack(name, x, y, *levels, fixture="Clothes Rail", length=3, breadth=1.1):
	return (name, fixture, x, y, length, breadth, [list(lv) for lv in levels])


KURTI = [f"KURTI-{c}-{s}" for c in ("RED", "GREEN", "YELLOW") for s in SIZES]
SHIRT = [f"SHIRT-{c}-{s}" for c in ("BLUE", "WHITE", "BLACK") for s in SIZES]
WOMEN = [
	(
		"Kurtis",
		"#db2777",
		[
			_rack("Kurtis 1", 0, 1, KURTI[:4]),
			_rack("Kurtis 2", 0, 3.6, KURTI[4:8]),
			_rack("Kurtis 3", 0, 6.2, KURTI[8:]),
		],
	),
	(
		"Sarees",
		"#7c3aed",
		[
			_rack(
				"Silk Sarees",
				5.4,
				1,
				["SAREE-PINK"],
				["SAREE-MAROON"],
				fixture="Table",
				length=4,
				breadth=1.6,
			),
			_rack(
				"Cotton Sarees",
				5.4,
				4.4,
				["SAREE-BLUE"],
				["SAREE-GREEN"],
				fixture="Table",
				length=4,
				breadth=1.6,
			),
			_rack("Dupattas", 5.4, 7.8, ["SCARF-YELLOW", "SCARF-PINK"], length=4),
		],
	),
	(
		"Western Wear",
		"#0d9488",
		[
			_rack("Dresses", 11.6, 1, ["DRESS-RED", "DRESS-NAVY"], length=4),
			_rack("Tops", 11.6, 3.6, ["TOP-WHITE", "TOP-ORANGE"], ["TOP-PURPLE"], length=4),
			_rack("Jackets", 11.6, 6.2, ["JACKET-BLACK", "JACKET-OLIVE"], length=4),
		],
	),
	(
		"Bags and Shoes",
		"#ca8a04",
		[
			_rack("Bags", 17.6, 1, ["BAG-BROWN"], ["BAG-BLACK"], ["BAG-BEIGE"], fixture="Shelf", length=4),
			_rack("Heels", 17.6, 4, ["HEEL-RED"], ["HEEL-BLACK"], ["HEEL-CREAM"], fixture="Shelf", length=4),
		],
	),
	(
		"Pay Here",
		"#475569",
		[("Till 4", "Till", 6, 11.6, 2.2, 1.2, []), ("Till 5", "Till", 9.4, 11.6, 2.2, 1.2, [])],
	),
]
MEN = [
	(
		"Shirts",
		"#2563eb",
		[
			_rack("Shirts 1", 0, 1, SHIRT[:4]),
			_rack("Shirts 2", 0, 3.6, SHIRT[4:8]),
			_rack("Shirts 3", 0, 6.2, SHIRT[8:]),
		],
	),
	(
		"Trousers",
		"#0f766e",
		[
			_rack(
				"Jeans",
				5.4,
				1,
				["JEANS-NAVY"],
				["JEANS-BLUE"],
				["JEANS-BLACK"],
				fixture="Table",
				length=4,
				breadth=1.8,
			),
			_rack(
				"Chinos", 5.4, 4.6, ["CHINO-BEIGE"], ["CHINO-OLIVE"], fixture="Table", length=4, breadth=1.8
			),
			_rack("Suits", 5.4, 8, ["SUIT-GREY", "SUIT-NAVY"], length=4),
		],
	),
	(
		"Kids",
		"#ea580c",
		[
			_rack("Kids Tops", 11.6, 1, ["KIDS-RED", "KIDS-YELLOW"], ["KIDS-BLUE", "KIDS-GREEN"], length=4),
			_rack("School Wear", 11.6, 3.8, ["SCHOOL-WHITE"], ["SCHOOL-NAVY"], length=4),
			_rack("Toys", 11.6, 6.6, ["TOY-RED"], ["TOY-BLUE"], ["TOY-GREEN"], fixture="Shelf", length=4),
		],
	),
	(
		"Shoes",
		"#57534e",
		[
			_rack(
				"Trainers", 17.6, 1, ["SHOE-WHITE"], ["SHOE-BLUE"], ["SHOE-RED"], fixture="Shelf", length=4
			),
			_rack("Formal Shoes", 17.6, 4, ["SHOE-BLACK"], ["SHOE-BROWN"], fixture="Shelf", length=4),
		],
	),
	(
		"Pay at the Till",
		"#475569",
		[("Till 6", "Till", 6, 11.6, 2.2, 1.2, []), ("Till 7", "Till", 9.4, 11.6, 2.2, 1.2, [])],
	),
]
PHONE = [f"PHONE-{c}-{s}" for c in ("BLACK", "BLUE", "WHITE") for s in STORAGES]
EVERYTHING = [
	(
		"Phones and Screens",
		"#2563eb",
		[
			_rack("Phones", 0, 1, PHONE[:3], PHONE[3:6], PHONE[6:], fixture="Display Table", length=5, breadth=1.4),
			_rack("Laptops", 0, 4, ["LAPTOP-GREY"], ["TABLET-BLACK"], fixture="Display Table", length=5, breadth=1.4),
			_rack("Televisions", 0, 7, ["TV-BLACK"], fixture="Floor Display", length=5, breadth=1.2),
		],
	),
	(
		"Watches and Jewellery",
		"#b45309",
		[
			_rack("Watches", 7, 1, ["WATCH", "WATCH-BLUE"], ["WATCH-BLACK"], fixture="Glass Case", length=3, breadth=0.9),
			_rack("Rings", 7, 4, ["RING", "PEARL"], ["CHAIN"], fixture="Glass Case", length=3, breadth=0.9),
		],
	),
	(
		"Pharmacy",
		"#0f766e",
		[
			_rack(
				"Medicines", 12, 1, ["TABLETS", "VITAMIN"], ["SYRUP", "TABLETS"], ["PLASTER", "CREAM"], ["VITAMIN"],
				fixture="Drawers", length=4, breadth=0.9,
			),
			_rack("Care", 12, 4, ["SYRUP", "CREAM"], ["VITAMIN"], ["PLASTER"], fixture="Shelf", length=4),
		],
	),
	(
		"Tools and Paint",
		"#ea580c",
		[
			_rack("Hand Tools", 18, 1, ["HAMMER", "PLIERS"], ["SCREWS", "CABLE"], ["PLIERS", "HAMMER"], fixture="Wall Hooks", length=4),
			_rack("Paint", 18, 4, ["PAINT-WHITE"], ["PAINT-BLUE"], fixture="Pallet", length=3, breadth=1.4),
		],
	),
	(
		"Books and Sport",
		"#7c3aed",
		[
			_rack("Books", 12, 7.2, ["NOVEL", "COOKBOOK"], ["ATLAS", "NOVEL"], ["COOKBOOK"], fixture="Shelf", length=4),
			_rack("Balls", 18, 7.4, ["BALL-ORANGE"], ["BALL-WHITE"], fixture="Fruit Stand", length=3, breadth=1.4),
		],
	),
	(
		"Furniture",
		"#57534e",
		[
			_rack("Sofas", 0, 10.4, ["SOFA-GREEN"], ["SOFA-BEIGE"], fixture="Floor Display", length=7, breadth=1.4),
			_rack("Kitchen", 8.4, 10.4, ["FRIDGE"], ["WASHER"], fixture="Floor Display", length=4, breadth=1.2),
		],
	),
	(
		"Pay Upstairs",
		"#475569",
		[("Till 8", "Till", 14, 11.6, 2.2, 1.2, []), ("Till 9", "Till", 17.4, 11.6, 2.2, 1.2, [])],
	),
]  # fmt: skip
FLOORS = {
	"Food Hall": (0, "Food Hall Stock", FOOD),
	"Women": (1, "Women Stock", WOMEN),
	"Men and Kids": (2, "Men and Kids Stock", MEN),
	"Electronics and Home": (3, "Electronics and Home Stock", EVERYTHING),
}
NAMES = {
	"APPLE": "Apples", "BANANA": "Bananas", "MANGO": "Mangoes", "TOMATO": "Tomatoes", "SPINACH": "Spinach", "CARROT": "Carrots",
	"MILK": "Milk 1 L", "CURD": "Curd 400 g", "BUTTER": "Yellow Butter 100 g", "CHEESE": "Orange Cheese 200 g",
	"WATER": "Water 1 L", "COLA": "Red Cola 750 ml", "LEMONADE": "Lemonade 750 ml", "JUICE": "Orange Juice 1 L",
	"CHIPS": "Potato Chips", "NUTS": "Roasted Nuts", "BISCUIT": "Butter Biscuits", "CHOCO": "Brown Chocolate Bar",
	"RICE": "Basmati Rice 5 kg", "FLOUR": "Beige Wheat Flour 5 kg", "SUGAR": "White Sugar 1 kg", "PULSES": "Yellow Lentils 1 kg",
	"OIL": "Sunflower Oil 1 L", "SPICES": "Red Chilli Powder", "PASTA": "Pasta 500 g", "SOAP": "Green Soap",
	"DETERG": "Blue Detergent 1 kg", "SHAMPOO": "Purple Shampoo", "TISSUE": "White Tissues",
	"BREAD": "Brown Bread", "BUNS": "Cream Buns", "CAKE": "Pink Cake",
	"TV-BLACK": "Black Television 55 inch", "WATCH": "Yellow Gold Watch", "RING": "Yellow Gold Ring", "PEARL": "White Pearl Earrings",
	"CHAIN": "Grey Silver Chain", "TABLETS": "White Tablets", "VITAMIN": "Orange Vitamin C", "SYRUP": "Red Cough Syrup",
	"PLASTER": "Beige Plasters", "CREAM": "Blue Skin Cream", "HAMMER": "Red Hammer", "PLIERS": "Blue Pliers", "SCREWS": "Screws, Box of 100",
	"CABLE": "Yellow Extension Cable", "NOVEL": "Navy Novel", "COOKBOOK": "Orange Cookbook", "ATLAS": "Green Atlas",
	"BALL-ORANGE": "Orange Basketball", "BALL-WHITE": "White Football", "FRIDGE": "White Refrigerator", "WASHER": "Grey Washing Machine",
}  # fmt: skip
LOOKS = {
	"PHONE": "Flat Pack", "TABLET": "Flat Pack", "LAPTOP": "Flat Pack", "TV": "Flat Pack", "SYRUP": "Bottle", "COLA": "Bottle",
	"WATER": "Bottle", "LEMONADE": "Bottle", "SHAMPOO": "Bottle", "OIL": "Bottle", "PAINT": "Can", "NOVEL": "Book", "COOKBOOK": "Book",
	"ATLAS": "Book", "BALL": "Ball", "PEARL": "Ball", "SOFA": "Furniture", "FRIDGE": "Big Item", "WASHER": "Big Item",
}  # fmt: skip
FULL = {"SOFA": 3, "FRIDGE": 3, "WASHER": 3, "TV": 6, "LAPTOP": 8, "TABLET": 10}
PRICE = {
	"KURTI": 1200,
	"SHIRT": 1500,
	"SAREE": 4500,
	"DRESS": 2600,
	"JACKET": 3800,
	"SUIT": 8900,
	"JEANS": 2200,
}
PRICE |= {"SHOE": 3200, "HEEL": 2400, "BAG": 2800, "CHINO": 1900, "SCHOOL": 700, "KIDS": 600, "TOY": 450}
PRICE |= {
	"PHONE": 24000,
	"LAPTOP": 52000,
	"TABLET": 18000,
	"TV": 46000,
	"WATCH": 8500,
	"RING": 21000,
	"PEARL": 6400,
}
PRICE |= {"CHAIN": 4200, "SOFA": 32000, "FRIDGE": 28000, "WASHER": 24000}
# gone or low on the shelf now: what the owner should see at a glance
SHARE = {
	"KURTI-RED-M": 0,
	"KURTI-GREEN-L": 0,
	"SHIRT-BLUE-M": 0,
	"SHIRT-WHITE-L": 0.2,
	"MANGO": 0.15,
	"CHOCO": 0,
}
SHARE |= {
	"JEANS-BLUE": 0,
	"SAREE-MAROON": 0.25,
	"SHOE-WHITE": 0,
	"MILK": 0.3,
	"COLA": 0.2,
	"TOY-RED": 0.3,
	"TISSUE": 0,
	"PHONE-BLACK-256": 0,
	"TABLETS": 0.2,
	"SOFA-BEIGE": 0.34,
	"PAINT-BLUE": 0.3,
}
# (days ago, item, pieces, why)
LOST = [
	(24, "PEARL", 2, "Not known"),
	(17, "PHONE-BLUE-128", 1, "Stolen"),
	(12, "JACKET-BLACK", 2, "Not known"),
	(9, "CHOCO", 11, "Not known"),
	(6, "MANGO", 9, "Expired"),
	(5, "BAG-BROWN", 1, "Stolen"),
	(3, "COLA", 4, "Broken"),
]
FAST = {
	"MILK",
	"BANANA",
	"BREAD",
	"CHIPS",
	"WATER",
	"KURTI-RED-M",
	"SHIRT-BLUE-M",
	"JEANS-BLUE",
	"SHOE-WHITE",
	"DRESS-RED",
}
ONLY_IN_WAREHOUSE = {
	"SHOE-WHITE": "A304",
	"CHOCO": "A305",
}  # these come from the rack hall of the demo warehouse


def _codes():
	return list(
		dict.fromkeys(
			c for _n, _t, zones in FLOORS.values() for z in zones for s in z[2] for lv in s[6] for c in lv
		)
	)


def item_names(prefix):
	"""Every item of the store, variants before their templates, so they can be deleted in this order."""
	return [prefix + c for c in [*_codes(), *TEMPLATES]]


def _name(code):
	kind, *rest = code.split("-")
	return NAMES.get(code) or " ".join(
		[rest[0].title(), {"KIDS": "Kids T-shirt", "SCHOOL": "School Shirt"}.get(kind, kind.title())]
	)


def _rate(code):
	return PRICE.get(code.split("-")[0], 40 + sum(ord(c) for c in code) % 12 * 15)


def build(company, root, prefix, hsn=None, group=None):
	level = lambda name: f"{name} - {frappe.get_cached_value('Company', company, 'abbr')}"  # noqa: E731
	_settings(level)
	_items(prefix, hsn, group)

	def make(name, parent, role=None, is_group=1, **more):
		return (
			frappe.get_doc(
				doctype="Warehouse",
				warehouse_name=name,
				company=company,
				parent_warehouse=parent,
				is_group=is_group,
				wt_warehouse_type=role,
				**more,
			)
			.insert()
			.name
		)

	store = make(
		"Demo Store", root, "Building", custom_wms_settings=STORE, wt_pos_x=2, wt_pos_y=2, wt_placed=1
	)
	# the rack hall stands beside it, so that one map shows both
	frappe.db.set_value("Warehouse", level("Demo Building"), {"wt_pos_x": 36, "wt_pos_y": 4, "wt_placed": 1})
	from warehouse_management.api.warehouse_3d import _create_locations, _location_plan

	basement = make("Basement", store, "Floor", wt_floor_no=-1, custom_wms_settings=company)
	_create_locations(
		basement, company, _location_plan("S-T", 3, 6, "{bay}{tier}{row:02d}", "{bay}-{row:02d}"), "Nos", 400
	)
	shelves = {}  # {item: [its levels]}
	till_of = {}
	for floor, (number, till, zones) in FLOORS.items():
		stock = make(till, root, is_group=0)
		parent = make(
			floor, store, "Floor", wt_floor_no=number, wt_sells_from=stock,
			custom_wms_settings={0: MARKET, 3: HOME}.get(number),
		)  # fmt: skip
		for zone, colour, slots in zones:
			inside = make(zone, parent, "Zone", wt_colour=colour) if zone else parent
			for slot, fixture, x, y, length, breadth, levels in slots:
				place = make(
					slot, inside, "Slot", wt_fixture=fixture, wt_pos_x=x, wt_pos_y=y, wt_placed=1,
					wt_length=length, wt_breadth=breadth,
				)  # fmt: skip
				for i, codes in enumerate(levels, start=1):
					at = make(f"{slot} / {i}", place, "Level", 0)
					for code in codes:
						shelves.setdefault(code, []).append(at)
						till_of[code] = stock
	_stock(company, level, prefix, till_of)
	_sales(company, prefix, till_of)
	_rules(prefix, shelves, till_of)
	_losses(company, prefix, till_of, shelves)
	return store


def _settings(level):
	common = dict(
		enable_color_by=1, enable_sales_view=1, enable_idle_view=1, enable_shop_look=1, enable_stacked_floors=1,
		stacked_first=1, enable_shelf_stock=1, enable_shelf_gaps=1, enable_live_sales=1, enable_replenishment=1,
		enable_wall_screen=1, enable_problem_pins=1, enable_scan_to_see=1, enable_map_moves=1,
		learn_shelves=1, enable_shelf_tags=1, enable_loss_watch=1, enable_item_history=1,
		refill_from=level("Demo Building"), label_zone="Department", label_level="Shelf",
	)  # fmt: skip
	frappe.get_doc(
		doctype="WMS Settings", settings_name=MARKET, store_type="Supermarket", shop_colour="#16a34a",
		label_slot="Aisle", enable_expiry_view=1, **common,
	).insert()  # fmt: skip
	colours = ("Red", "Green", "Yellow", "Blue", "White", "Black")
	for name, values in {SIZE: SIZES, COLOUR: colours, STORAGE: STORAGES.values()}.items():
		frappe.get_doc(
			doctype="Item Attribute",
			attribute_name=name,
			item_attribute_values=[{"attribute_value": v, "abbr": v.upper()} for v in values],
		).insert()
	frappe.get_doc(
		doctype="WMS Settings", settings_name=STORE, store_type="Clothing Store", shop_colour="#be185d",
		label_slot="Stand", enable_size_grid=1, size_attribute=SIZE, **common,
	).insert()  # fmt: skip
	frappe.get_doc(
		doctype="WMS Settings", settings_name=HOME, store_type="Electronics Store", shop_colour="#0369a1",
		label_slot="Stand", enable_size_grid=1, size_attribute=STORAGE, **common,
	).insert()  # fmt: skip


def _items(prefix, hsn, group):
	def make(code, name, **more):
		item = frappe.get_doc(
			doctype="Item", item_code=prefix + code, item_name=name, item_group=group, stock_uom="Nos",
			wt_look=LOOKS.get(code.split("-")[0]), is_stock_item=1, valuation_rate=round(_rate(code) * 0.6), weight_per_unit=0.4, weight_uom="Kg", **more,
		)  # fmt: skip
		item.flags.ignore_mandatory = True
		if hsn:
			item.gst_hsn_code = hsn
		item.insert()

	for code, (name, across) in TEMPLATES.items():
		make(code, name, has_variants=1, attributes=[{"attribute": COLOUR}, {"attribute": across}])
	for code in _codes():
		kind, *rest = code.split("-")
		if len(rest) < 2:
			make(code, _name(code))
			continue
		name, across = TEMPLATES[kind]
		colour, size = rest[0].title(), STORAGES.get(rest[1], rest[1])
		make(
			code,
			f"{name} {colour} {size}",
			variant_of=prefix + kind,
			attributes=[
				{"attribute": COLOUR, "attribute_value": colour},
				{"attribute": across, "attribute_value": size},
			],
		)


def _full(code):
	return FULL.get(code.split("-")[0]) or (8 if code.count("-") == 2 else 12 if "-" in code else 40)


def _stock(company, level, prefix, till_of):
	"""Everything arrived three weeks ago: on the shop floors, in the basement and a little in the rack hall."""
	bays = [level(f"{b}{t}{r:02d}") for b in "ST" for t in (1, 2, 3) for r in range(1, 7)]
	rows = [(c, t, _full(c) * 6) for c, t in till_of.items()]
	rows += [
		(c, level(ONLY_IN_WAREHOUSE[c]) if c in ONLY_IN_WAREHOUSE else bays[i % 30], _full(c) * 2)
		for i, c in enumerate(till_of)
		if c != "TISSUE"  # sold out everywhere
	]
	entry = frappe.get_doc(
		doctype="Stock Entry", stock_entry_type="Material Receipt", purpose="Material Receipt", company=company,
		set_posting_time=1, posting_date=add_days(nowdate(), -21), posting_time="08:00:00",
		items=[{"item_code": prefix + c, "t_warehouse": w, "qty": q, "basic_rate": _rate(c) * 0.6} for c, w, q in rows],
	)  # fmt: skip
	entry.insert()
	entry.submit()


def _sales(company, prefix, till_of):
	leaf = {"is_group": 0}
	customer = frappe.get_doc(
		doctype="Customer",
		customer_name=prefix + WALK_IN,
		customer_group=frappe.db.get_value("Customer Group", leaf, "name"),
		territory=frappe.db.get_value("Territory", leaf, "name"),
	)
	customer.flags.ignore_mandatory = True
	customer.insert()
	dice = random.Random(7)  # the same store every time
	now = now_datetime()
	early = now.hour < 1  # just after midnight there is no "earlier today"
	for till in dict.fromkeys(till_of.values()):
		mine = [c for c, t in till_of.items() if t == till and c != STOLEN]
		for when in (
			add_to_date(now, days=-12),
			add_to_date(now, days=-5),
			add_to_date(now, minutes=-1 if early else -50),
		):
			lines = [(c, dice.randint(4, 9) if c in FAST else dice.randint(0, 3)) for c in mine]
			sell(company, prefix, till, [(c, q) for c, q in lines if q], when)
	for ago in range(14, 0, -1):  # one shelf sold a piece every day until six days ago
		steady = [("CABLE", 1)] + ([(STOLEN, 1)] if ago > 6 else [])
		sell(company, prefix, till_of[STOLEN], steady, add_to_date(now, days=-ago))


def sell(company, prefix, till, lines, when=None):
	"""One sale at a till: a Sales Invoice that takes its stock at once, as ERPNext's Point of Sale makes it."""
	when = when or now_datetime()
	invoice = frappe.get_doc(
		doctype="Sales Invoice", company=company, customer=prefix + WALK_IN, update_stock=1, set_posting_time=1,
		posting_date=when.date(), posting_time=when.time(), due_date=when.date(),
		items=[{"item_code": prefix + c, "qty": q, "rate": _rate(c), "warehouse": till} for c, q in lines],
	)  # fmt: skip
	invoice.flags.ignore_mandatory = True
	invoice.insert()
	invoice.submit()
	return invoice.name


def _rules(prefix, shelves, till_of):
	"""What belongs where, and what was found there at the check of this morning."""
	now = now_datetime()
	stock = {
		(b.item_code, b.warehouse): b.actual_qty
		for b in frappe.get_all(
			"Bin",
			{"warehouse": ["in", list(set(till_of.values()))]},
			["item_code", "warehouse", "actual_qty"],
		)
	}
	for n, (code, levels) in enumerate(shelves.items()):
		full = _full(code)
		for order, level in enumerate(levels, start=1):
			rule = frappe.get_doc(
				doctype="Refill Rule", item_code=prefix + code, warehouse=level, min_qty=round(full * 0.3),
				max_qty=full, sell_order=order,
			).insert()  # fmt: skip
			rule.db_set(
				{
					"shelf_qty": round(full * SHARE.get(code, 0.6 + n * 7 % 5 / 10)),
					"floor_qty": stock.get((prefix + code, till_of[code]), 0),
					"settled_at": now,
					"checked_at": add_to_date(now, days=-15)
					if code == STOLEN
					else add_to_date(now, hours=-(n % 9) - 1),
					"taken_qty": full * (2 if order == 1 else 1) if len(levels) > 1 else 0,
				},
				update_modified=False,
			)


def _losses(company, prefix, till_of, shelves):
	"""What earlier checks found missing."""
	for ago, code, qty, reason in LOST:
		level, full = shelves[code][0], _full(code)
		doc = frappe.get_doc(
			doctype="Shelf Check", item_code=prefix + code, warehouse=level, till_warehouse=till_of[code], company=company,
			expected=full, counted=full - qty, difference=-qty, value=-qty * _rate(code) * 0.6, reason=reason,
		).insert()  # fmt: skip
		doc.db_set("creation", add_to_date(now_datetime(), days=-ago), update_modified=False)
