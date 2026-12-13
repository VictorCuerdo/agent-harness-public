"""Billing helpers."""

TAX_DEFAULT = 0.21


def calculate_total(items, tax_rate=TAX_DEFAULT):
    """Sum item price * qty and apply tax."""
    subtotal = sum(i["price"] * i["qty"] for i in items)
    return round(subtotal * (1 + tax_rate), 2)
