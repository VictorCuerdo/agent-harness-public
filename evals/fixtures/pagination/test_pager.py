import unittest
from pager import page


class PageTest(unittest.TestCase):
    def test_first_item(self):
        self.assertEqual(page(list(range(25)), 1)[0], 0)

    def test_second_page_starts_at_ten(self):
        self.assertEqual(page(list(range(25)), 2)[0], 10)


if __name__ == "__main__":
    unittest.main()
