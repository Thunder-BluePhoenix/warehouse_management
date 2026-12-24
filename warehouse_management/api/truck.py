"""A loading plan for a Delivery Trip: the last stop goes in first, against the cabin, so the first one is at the door."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from warehouse_management.api.fit import box
from warehouse_management.api.warehouse_3d import kg_per_unit
from warehouse_management.warehouse_management_system.doctype.wms_settings.wms_settings import settings_for


def _goods(delivery_note):
	"""(m³, kg, [items without a size], [items without a weight]) of a Delivery Note, product bundles by their parts."""
	doc = frappe.get_doc("Delivery Note", delivery_note)
	doc.check_permission("read")
	bundles = {p.parent_detail_docname for p in doc.packed_items}
	lines = [(r.item_code, flt(r.stock_qty)) for r in doc.items if r.name not in bundles]
	lines += [(p.item_code, flt(p.qty)) for p in doc.packed_items]
	volume = kg = 0.0
	no_size, no_weight = set(), set()
	for code, qty in lines:
		item = frappe.get_cached_value(
			"Item", code, ["is_stock_item", "stock_uom", "weight_per_unit", "weight_uom"], as_dict=True
		)
		if not item.is_stock_item:
			continue
		if one := box(code):
			volume += one[0] * one[1] * one[2] * qty
		else:
			no_size.add(code)
		if each := kg_per_unit(item.stock_uom, item.weight_per_unit, item.weight_uom):
			kg += each * qty
		else:
			no_weight.add(code)
	warehouse = next((r.warehouse for r in doc.items if r.warehouse), None)
	return frappe._dict(volume=volume, kg=kg, no_size=no_size, no_weight=no_weight, warehouse=warehouse)


@frappe.whitelist()
def get_plan(delivery_trip: str, size: str | None = None):
	"""{sizes, size, stops: [{from, to} in metres from the cabin]}; sizes is empty while the plan is switched off."""
	trip = frappe.get_doc("Delivery Trip", delivery_trip)
	trip.check_permission("read")
	stops = [s for s in trip.delivery_stops if s.delivery_note]
	goods = {s.name: _goods(s.delivery_note) for s in stops}
	first = next((g.warehouse for g in goods.values() if g.warehouse), None)
	settings = settings_for(first)
	sizes = [v for v in settings.vehicle_sizes or [] if v.length and v.width and v.height]
	if not cint(settings.get("enable_loading_plan")) or not sizes:
		return {"sizes": []}
	truck = next((v for v in sizes if v.size_name == size), None)
	truck = truck or next((v for v in sizes if v.vehicle and v.vehicle == trip.vehicle), sizes[0])
	packed = min(max(flt(settings.load_fill_percent) or 80, 10), 100) / 100
	at, out = 0.0, []
	for s in reversed(stops):
		g = goods[s.name]
		# ponytail: a slice of the truck per stop, by volume; no box-by-box stacking
		deep = g.volume / (flt(truck.width) * flt(truck.height) * packed)
		out.append(
			{
				"stop": s.idx,
				"customer": s.customer,
				"delivery_note": s.delivery_note,
				"from": round(at, 2),
				"to": round(at + deep, 2),
				"volume": round(g.volume, 3),
				"kg": round(g.kg, 1),
			}
		)
		at += deep
	kg = sum(g.kg for g in goods.values())
	warnings = []
	if at > flt(truck.length) + 0.005:
		warnings.append(_("{0} m too long for this vehicle.").format(f"{at - flt(truck.length):.2f}"))
	if flt(truck.max_kg) and kg > flt(truck.max_kg):
		warnings.append(_("{0} kg too heavy for this vehicle.").format(f"{kg - flt(truck.max_kg):.0f}"))
	for field, text in (
		("no_size", _("No size, not in the plan")),
		("no_weight", _("No weight, not counted")),
	):
		if codes := sorted(set().union(*(g[field] for g in goods.values()))):
			warnings.append(f"{text}: {', '.join(codes)}")
	return {
		"sizes": [v.size_name for v in sizes],
		"size": truck.size_name,
		"length": flt(truck.length),
		"width": flt(truck.width),
		"max_kg": flt(truck.max_kg),
		"used": round(at, 2),
		"kg": round(kg, 1),
		"stops": out,
		"warnings": warnings,
	}
