# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

SHOP = (
	"enable_shop_look",
	"enable_stacked_floors",
	"enable_shelf_stock",
	"enable_shelf_gaps",
	"enable_live_sales",
	"enable_sales_view",
	"enable_replenishment",
	"learn_shelves",
)
NAMES = {"label_zone": "Department", "label_slot": "Stand", "label_level": "Shelf"}
# name: (what a slot is drawn as, the features beside SHOP, names that differ)
TYPES = {
	"Supermarket": ("Shelf", ("enable_expiry_view",), {"label_slot": "Aisle"}),
	"Clothing Store": ("Clothes Rail", ("enable_size_grid", "enable_shelf_tags"), {}),
	"Shoe Store": ("Shelf", ("enable_size_grid",), {}),
	"Electronics Store": ("Display Table", ("enable_size_grid", "enable_loss_watch"), {}),
	"Pharmacy": ("Drawers", ("enable_expiry_view", "enable_loss_watch"), {"label_slot": "Cabinet"}),
	"Hardware Store": ("Wall Hooks", ("enable_size_grid",), {"label_slot": "Bay"}),
	"Furniture Store": ("Floor Display", (), {"label_zone": "Room", "label_level": "Place"}),
	"Jewellery Store": (
		"Glass Case",
		("enable_loss_watch",),
		{"label_slot": "Counter", "label_level": "Tray"},
	),
	"Book and Toy Store": ("Shelf", (), {}),
	"Auto Parts Store": ("Drawers", (), {"label_slot": "Cabinet"}),
	"Other Shop": ("Shelf", (), {}),
	"Mall": ("Shelf", (), {"label_building": "Mall", "label_zone": "Shop"}),
}


class PlaceType(Document):
	"""A kind of business: which features suit it, what it calls its places and what its slots look like. The ones below
	come with the app; anybody may change them or make their own."""


def ensure_types():
	"""After install and migrate: add the types that are missing. One that exists is left as its owner made it."""
	have = set(frappe.get_all("Place Type", pluck="name"))
	for name in ("Warehouse", *TYPES):
		if name in have:
			continue
		fixture, more, names = TYPES.get(name, ("Shelf", None, {}))
		doc = frappe.new_doc("Place Type")
		doc.update({"type_name": name, "default_fixture": fixture})
		if more is not None:
			doc.update({**dict.fromkeys((*SHOP, *more), 1), **NAMES, **names})
		doc.insert(ignore_permissions=True)
