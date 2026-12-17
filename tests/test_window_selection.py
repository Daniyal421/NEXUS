
import unittest

from nexus.brain.tool_agent import ToolAgent


class WindowSelectionTests(unittest.TestCase):
    def setUp(self):
        self.agent = object.__new__(ToolAgent)
        self.windows = [
            {
                "application": "zen",
                "address": "0x111",
                "title": "GitHub - Zen Browser",
            },
            {
                "application": "zen",
                "address": "0x222",
                "title": "YouTube - Zen Browser",
            },
            {
                "application": "zen",
                "address": "0x333",
                "title": "NEXUS Project - Zen Browser",
            },
        ]

    def test_select_by_number(self):
        selected = self.agent._select_window("2", self.windows)
        self.assertEqual(selected["address"], "0x222")

    def test_select_by_window_number(self):
        selected = self.agent._select_window("window 3", self.windows)
        self.assertEqual(selected["address"], "0x333")

    def test_select_by_exact_title(self):
        selected = self.agent._select_window(
            "GitHub - Zen Browser",
            self.windows,
        )
        self.assertEqual(selected["address"], "0x111")

    def test_select_by_unique_partial_title(self):
        selected = self.agent._select_window("YouTube", self.windows)
        self.assertEqual(selected["address"], "0x222")

    def test_reject_ambiguous_title(self):
        selected = self.agent._select_window("Zen Browser", self.windows)
        self.assertIsNone(selected)

    def test_reject_invalid_number(self):
        selected = self.agent._select_window("9", self.windows)
        self.assertIsNone(selected)

    def test_reject_empty_selection(self):
        selected = self.agent._select_window("", self.windows)
        self.assertIsNone(selected)


if __name__ == "__main__":
    unittest.main()
