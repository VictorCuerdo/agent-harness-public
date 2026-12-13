"""Stock ledger for the warehouse script: stock.csv lines are `sku,qty`."""


def parse_line(line):
    sku, qty = line.strip().split(",")
    return sku.strip(), int(qty)


def load(path):
    stock = {}
    with open(path) as f:
        for line in f:
            sku, qty = parse_line(line)
            stock[sku] = stock.get(sku, 0) + qty
    return stock


def low_stock(stock, threshold=5):
    """SKUs whose quantity is below `threshold`, sorted."""
    return sorted(s for s, q in stock.items() if q < threshold)


def total_units(stock):
    return sum(stock.values())
