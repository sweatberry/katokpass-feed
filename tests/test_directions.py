"""Мальдивы и Индия: раздел «Туда-обратно» и доллары в сноске."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
from post_parser import parse_post  # noqa: E402

POSTED = datetime(2026, 12, 27, 8, 41, tzinfo=timezone.utc)


def parse(text):
    return parse_post(text, 1, POSTED, "Тест")


MALDIVES = """🇲🇻 МАЛЬДИВЫ

Мале – Алматы
28.12 - 89 000 (7)
29.12 - 89 000

Туда-обратно
29.12 - 31.12 - 178 000
29.12 - 10.01 - 418 000 (1)

Багаж 23 + 8 кг
"""

INDIA = """🇮🇳 Алматы – Гоа – Алматы

S 06.01 - 13.01 = 310 000
S 13.01 - 20.01 = 282 000 (4)

S - SCAT
Багаж 23 + 5 кг
"""


class RoundTripDirection(unittest.TestCase):
    def test_round_trip_goes_from_kazakhstan(self):
        trips = [(d.origin, d.destination, d.toCountry, d.trip) for d in parse(MALDIVES)]
        self.assertEqual(trips[:2], [("Мале", "Алматы", "Казахстан", "oneWay")] * 2)
        self.assertEqual(trips[2:], [("Алматы", "Мале", "Мальдивы", "roundTrip")] * 2)

    def test_dates_and_price_are_kept(self):
        d = parse(MALDIVES)[3]
        self.assertEqual((d.departure, d.returnDate, d.price, d.seats), ("2026-12-29", "2027-01-10", 418000, 1))

    def test_foreign_departure_stays(self):
        # Шарджа – Бишкек: Казахстана в маршруте нет, направление не трогаем.
        d = parse("Шарджа – Бишкек – Шарджа\n05.01 - 12.01 - 150 000\n")[0]
        self.assertEqual((d.origin, d.destination), ("Шарджа", "Бишкек"))


class DollarInFootnote(unittest.TestCase):
    def test_visa_in_dollars_does_not_hide_flights(self):
        plain = parse(INDIA)
        self.assertEqual(len(plain), 2)
        for note in ("Виза в Индию — $25", "Стоимость визы 25$", "Доплата за багаж 50 USD", "Туристический сбор 10 €"):
            with self.subTest(note):
                self.assertEqual(parse(INDIA + "\n" + note), plain)

    def test_tickets_in_dollars_are_still_skipped(self):
        self.assertEqual(parse(INDIA + "\nЦены указаны в $"), [])
        self.assertEqual(parse(INDIA.replace("310 000", "310 000 ₽")), [])


if __name__ == "__main__":
    unittest.main()
