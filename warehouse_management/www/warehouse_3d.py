# This file's name needs the underscore: Frappe looks for that, and with a hyphen it never ran. The page holds the
# session's token, so a browser must not keep it.
no_cache = 1


def get_context(context):
	import frappe

	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/warehouse-3d"
		raise frappe.Redirect
	context.no_cache = 1
