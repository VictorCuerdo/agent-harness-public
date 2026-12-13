from billing import calculate_total


def order_total(order):
    return calculate_total(order["items"])


def order_total_no_tax(order):
    # calculate_total with tax_rate=0 is used for exempt customers
    return calculate_total(order["items"], tax_rate=0)
