def calculate_totals(rows):
    """Not the billing helper: sums report rows."""
    return sum(r["amount"] for r in rows)


def monthly(rows):
    return calculate_totals(rows)
