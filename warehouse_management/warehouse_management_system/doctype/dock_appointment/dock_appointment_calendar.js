// Copyright (c) 2026, Thunder BluePhoenix and contributors
// For license information, please see license.txt

frappe.views.calendar["Dock Appointment"] = {
	field_map: { start: "starts", end: "ends", id: "name", title: "title", color: "color" },
	get_events_method:
		"warehouse_management.warehouse_management_system.doctype.dock_appointment.dock_appointment.get_events",
};
