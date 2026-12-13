"""Plain-text stock report: `python3 report.py stock.csv`."""
import sys

from inventory import load, low_stock


def format_report(stock):
    lines = [f"{sku:<8}{qty:>5}" for sku, qty in sorted(stock.items())]
    low = low_stock(stock)
    if low:
        lines.append("LOW: " + ", ".join(low))
    return "\n".join(lines)


if __name__ == "__main__":
    print(format_report(load(sys.argv[1] if len(sys.argv) > 1 else "stock.csv")))
