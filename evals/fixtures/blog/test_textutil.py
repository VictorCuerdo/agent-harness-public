import unittest
from textutil import slugify


class SlugifyTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("Hello, World!"), "hello-world")

    def test_accents(self):
        self.assertEqual(slugify("Canción Ñandú"), "cancion-nandu")


if __name__ == "__main__":
    unittest.main()
