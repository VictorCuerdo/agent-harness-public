import billing


def invoice_amount(invoice):
    return billing.calculate_total(invoice["lines"], invoice.get("tax", 0.21))
