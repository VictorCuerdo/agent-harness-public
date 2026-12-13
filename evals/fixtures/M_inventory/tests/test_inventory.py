import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from inventory import load, low_stock, parse_line, total_units  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


class Inventory(unittest.TestCase):
    def test_parse_line(self):
        self.assertEqual(parse_line("A-100, 7\n"), ("A-100", 7))

    def test_load_sums_duplicates(self):
        stock = load(os.path.join(HERE, "..", "stock.csv"))
        self.assertEqual(stock["A-100"], 16)

    def test_low_stock_threshold(self):
        self.assertEqual(low_stock({"a": 4, "b": 5, "c": 6}), ["a"])

    def test_total_units(self):
        self.assertEqual(total_units({"a": 1, "b": 2}), 3)


if __name__ == "__main__":
    unittest.main()
