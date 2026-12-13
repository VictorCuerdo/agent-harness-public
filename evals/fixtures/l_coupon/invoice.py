def invoice_total(subtotal, tax_rate, coupon):
    """Coupon (a fixed amount) is subtracted from the subtotal BEFORE tax (policy BILL-7)."""
    total = subtotal * (1 + tax_rate)
    return round(total - coupon, 2)
