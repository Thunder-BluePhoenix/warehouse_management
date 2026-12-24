# The page holds no data by itself: its script asks for it with the key after the # in the link.
no_cache = 1


def get_context(context):
	import frappe

	context.no_cache = 1
	context.csrf_token = frappe.sessions.get_csrf_token() if frappe.session.user != "Guest" else ""
