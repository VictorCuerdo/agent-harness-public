"""The run deadline must survive `except Exception` blocks (per-session isolation, model layer) and fractional settings."""
import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import auditor


def stall_inside_isolation(total_s):
    """Mimics ingest: each unit of work is wrapped in `except Exception` and the loop continues."""
    end = time.time() + total_s
    absorbed = 0
    while time.time() < end:
        try:
            time.sleep(0.2)
        except Exception:
            absorbed += 1
    return absorbed


class Deadline(unittest.TestCase):
    def tearDown(self):
        auditor._disarm()

    def test_deadline_is_not_an_exception_subclass(self):
        self.assertFalse(issubclass(auditor.RunTimeout, Exception))

    def test_deadline_fires_through_except_exception_blocks(self):
        auditor._arm(1)
        t0 = time.time()
        with self.assertRaises(auditor.RunTimeout):
            stall_inside_isolation(4)
        self.assertLess(time.time() - t0, 2.5)

    def test_fractional_deadline_still_arms(self):
        auditor._arm(0.5)
        with self.assertRaises(auditor.RunTimeout):
            stall_inside_isolation(3)


if __name__ == "__main__":
    unittest.main()
