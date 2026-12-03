from __future__ import annotations
import unittest
from tapewatch.cli import main

class DashboardBindSafetyTests(unittest.TestCase):
    def test_dashboard_rejects_non_loopback_bind(self):
        with self.assertRaises(SystemExit) as result:
            main(["dashboard", "--host", "0.0.0.0"])
        self.assertEqual(result.exception.code, 2)

if __name__ == "__main__":
    unittest.main()
