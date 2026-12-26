"""Рейсы с вылетом сегодня: два часа в ленте. python -m unittest discover -s tests"""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import collect  # noqa: E402
from post_parser import parse_post  # noqa: E402

UTC = timezone.utc
POSTED = datetime(2026, 12, 26, 10, 40, tzinfo=UTC)      # 15:40 в Алматы
TODAY, TOMORROW = "2026-12-26", "2026-12-27"


def usual(posted=POSTED):
    return collect.iso(posted + timedelta(hours=24))


class SameDayTest(unittest.TestCase):
    def setUp(self):
        self.state = {"day": TODAY, "seen": {}}

    def expiry(self, now, departure=TODAY, posted=POSTED, key="0-1"):
        return collect.feed_expiry(departure, usual(posted), posted, key, now, self.state)

    def test_two_hours_from_first_appearance(self):
        first = POSTED + timedelta(minutes=12)
        end = collect.iso(first + timedelta(hours=2))
        self.assertEqual(self.expiry(first), end)
        # Следующие запуски срок не продлевают.
        self.assertEqual(self.expiry(first + timedelta(minutes=105)), end)
        self.assertIsNone(self.expiry(first + timedelta(hours=2)))
        self.assertIsNone(self.expiry(first + timedelta(hours=5)))

    def test_tomorrow_is_unchanged(self):
        self.assertEqual(self.expiry(POSTED, departure=TOMORROW), usual())
        self.assertEqual(self.state["seen"], {})

    def test_yesterdays_post_does_not_come_back(self):
        posted = POSTED - timedelta(days=1) + timedelta(hours=2)
        self.assertIsNone(self.expiry(POSTED, posted=posted))

    def test_departed_yesterday(self):
        self.assertIsNone(self.expiry(POSTED, departure="2026-12-25"))

    def test_late_collector_counts_from_post(self):
        self.assertEqual(self.expiry(POSTED + timedelta(minutes=90)), collect.iso(POSTED + timedelta(hours=2)))
        self.assertIsNone(self.expiry(POSTED + timedelta(hours=3), key="0-2"))

    def test_almaty_midnight(self):
        posted = datetime(2026, 12, 25, 19, 30, tzinfo=UTC)   # 00:30 26-го в Алматы
        self.assertIsNotNone(self.expiry(posted + timedelta(minutes=5), posted=posted))

    def test_state_survives_and_resets_next_day(self):
        with tempfile.TemporaryDirectory() as folder:
            old, collect.SAME_DAY_STATE = collect.SAME_DAY_STATE, Path(folder) / "docs" / "same_day.json"
            try:
                collect.save_same_day(self.state)
                self.assertFalse(collect.SAME_DAY_STATE.exists())
                self.expiry(POSTED)
                collect.save_same_day(self.state)
                self.assertEqual(collect.load_same_day(POSTED), self.state)
                self.assertEqual(collect.load_same_day(POSTED + timedelta(days=1)),
                                 {"day": TOMORROW, "seen": {}})
            finally:
                collect.SAME_DAY_STATE = old

    def test_real_post(self):
        text = ("🇻🇳 Астана — Нячанг — Астана (ASTANA — NHA TRANG — ASTANA) | RT\n\n"
                "26.12–02.01 — 165 000 KZT — SCAT\n\n🔥 Открылись места! Сегодня вылет. Суперцена!")
        deals = parse_post(text, 1, POSTED, "x", timedelta(hours=24))
        self.assertEqual([(d.origin, d.destination, d.departure) for d in deals], [("Астана", "Нячанг", TODAY)])
        self.assertIsNotNone(self.expiry(POSTED, departure=deals[0].departure))


if __name__ == "__main__":
    unittest.main()
