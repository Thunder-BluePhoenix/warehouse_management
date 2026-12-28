# Copyright (c) 2026, Thunder BluePhoenix and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class ShelfCheck(Document):
	"""One item that a shelf check found different from what was expected (api/losses.py). Made by the app only."""
