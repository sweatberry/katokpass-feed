"""Правила пушей: без сети и без Firebase — проверяем только, что и кому решено отправить."""
import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

from push import (deal_message, flight_topic, kk_from, lowest_for, plan, tour_dates,  # noqa: E402
                  tour_message)

ALMATY = timezone(timedelta(hours=5))


def at(hour: int, day: int = 30) -> datetime:
    return datetime(2026, 10, day, hour, 5, tzinfo=ALMATY)


def deal(id_: str, price: int, to: str = "Анталия", country: str = "Турция", origin: str = "Алматы") -> dict:
    return {"id": id_, "from": origin, "to": to, "country": country, "toCountry": country,
            "departure": "2026-11-12", "returnDate": None, "price": price, "trip": "roundTrip",
            "airline": "SCAT", "seats": 3}


def feed(*deals) -> dict:
    return {"deals": list(deals)}


def topics_of(pushes) -> set:
    return {t for p in pushes for t in p.topics}


def other(id_: str, price: int, day: int = 14) -> dict:
    """Другая дата на том же маршруте — это новый рейс, а не повтор."""
    return {**deal(id_, price), "departure": f"2026-11-{day}"}


EMPTY = {"day": "2026-10-30", "seenDeals": [], "seenTours": [], "topics": {}}


class TopicName(unittest.TestCase):
    def test_known_value(self):
        # То же значение проверяет приложение (PushTopics.flight) — формулы должны совпадать.
        self.assertEqual(flight_topic("Турция", "Алматы", 120000, "ru", "i"), "f_fa063bece8803c44763c77ef")

    def test_valid_for_fcm(self):
        t = flight_topic("Южная Корея", None, 500000, "kk", "e")
        self.assertRegex(t, r"^[a-zA-Z0-9_]+$")


class FirstRun(unittest.TestCase):
    def test_remembers_without_sending(self):
        pushes, state, _ = plan(feed(deal("a", 80000)), {"tours": [{"id": "9", "title": "Япония"}]}, None, at(12))
        self.assertEqual(pushes, [])
        self.assertEqual((state["seenDeals"], state["seenTours"]), (["a"], ["9"]))


class Deals(unittest.TestCase):
    def test_goes_to_topics_with_threshold_above_price(self):
        pushes, _, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        sent = topics_of(pushes)
        self.assertIn(flight_topic("Турция", "Алматы", 90000, "ru", "i"), sent)
        self.assertIn(flight_topic("Турция", None, 500000, "kk", "i"), sent)
        self.assertNotIn(flight_topic("Турция", "Алматы", 80000, "ru", "i"), sent)
        self.assertNotIn(flight_topic("Турция", "Астана", 90000, "ru", "i"), sent)

    def test_conditions_have_at_most_five_topics(self):
        pushes, _, _ = plan(feed(deal("a", 20000)), None, EMPTY, at(12))
        self.assertTrue(all(1 <= len(p.topics) <= 5 for p in pushes))
        self.assertIn("condition", pushes[0].fcm()["message"])

    def test_evening_mode_gets_only_super_cheap(self):
        pushes, _, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        sent = topics_of(pushes)
        self.assertNotIn(flight_topic("Турция", "Алматы", 150000, "ru", "e"), sent)   # 89×2 > 150
        self.assertIn(flight_topic("Турция", "Алматы", 200000, "ru", "e"), sent)      # 89×2 ≤ 200

    def test_one_instant_per_topic_per_day_rest_to_digest(self):
        pushes, state, _ = plan(feed(deal("a", 89000), other("b", 95000), other("c", 97000, 15)), None, EMPTY, at(12))
        topic = flight_topic("Турция", "Алматы", 120000, "ru", "i")
        self.assertEqual(sum(topic in p.topics for p in pushes), 1)
        self.assertEqual(state["topics"][topic]["held"], ["b", "c"])

        # в 19:00 — сводка с отложенным рейсом
        pushes, state, _ = plan(feed(deal("a", 89000), other("b", 95000), other("c", 97000, 15)), None, state, at(19))
        digest = [p for p in pushes if topic in p.topics]
        self.assertEqual(len(digest), 1)
        self.assertIn("🇹🇷 Турция: 2 новых рейса", digest[0].title)
        self.assertTrue(state["topics"][topic]["digest"])

        # второй раз сводка в тот же день не приходит
        pushes, _, _ = plan(feed(deal("a", 89000), other("b", 95000), other("c", 97000, 15)), None, state, at(20))
        self.assertEqual(pushes, [])

    def test_night_waits_for_morning(self):
        pushes, state, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(23))
        self.assertEqual(pushes, [])
        self.assertEqual(state["seenDeals"], [])
        pushes, state, _ = plan(feed(deal("a", 89000)), None, {**state, "day": "2026-10-30"}, at(9, day=31))
        self.assertTrue(pushes)
        self.assertEqual(state["seenDeals"], ["a"])

    def test_new_day_resets_limits(self):
        _, state, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        pushes, _, _ = plan(feed(deal("a", 89000), other("b", 95000), other("c", 97000, 15)), None, state, at(10, day=31))
        self.assertIn(flight_topic("Турция", "Алматы", 120000, "ru", "i"), topics_of(pushes))

    def test_same_deal_not_sent_twice(self):
        _, state, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        pushes, _, _ = plan(feed(deal("a", 89000)), None, state, at(13))
        self.assertEqual(pushes, [])

    TOPIC = flight_topic("Турция", "Алматы", 120000, "ru", "i")

    def run_at(self, state, *deals, day=31, hour=12):
        pushes, state, _ = plan(feed(*deals), None, state, at(hour, day=day))
        return topics_of(pushes), state

    def test_reposted_flight_is_silent(self):
        """Агентство публикует тот же рейс каждый день под новым номером — пуш только один."""
        _, state = self.run_at(EMPTY, deal("a", 89000), day=30)
        for id_, price in (("b", 89000), ("c", 95000), ("d", 86000)):     # та же цена, дороже, чуть дешевле
            sent, state = self.run_at(state, deal(id_, price))
            self.assertNotIn(self.TOPIC, sent)

    def test_reposted_flight_much_cheaper_is_news(self):
        _, state = self.run_at(EMPTY, deal("a", 89000), day=30)
        sent, _ = self.run_at(state, deal("b", 80000))
        self.assertIn(self.TOPIC, sent)

    def test_small_drop_is_news_for_lower_threshold(self):
        """Было 92 000, стало 89 000: для порога «до 90 000» этот рейс новый — и только один раз."""
        low = flight_topic("Турция", "Алматы", 90000, "ru", "i")
        _, state = self.run_at(EMPTY, deal("a", 92000), day=30)
        sent, state = self.run_at(state, deal("b", 89000))
        self.assertIn(low, sent)
        self.assertNotIn(self.TOPIC, sent)
        state["topics"] = {}                                              # лимиты дня тут ни при чём
        sent, _ = self.run_at(state, deal("c", 89000))
        self.assertNotIn(low, sent)

    def test_second_push_only_when_a_fifth_cheaper(self):
        _, state = self.run_at(EMPTY, deal("a", 100000), day=30, hour=10)
        sent, state = self.run_at(state, other("b", 90000), day=30, hour=11)
        self.assertNotIn(self.TOPIC, sent)
        sent, state = self.run_at(state, other("c", 79000, 15), day=30, hour=12)
        self.assertIn(self.TOPIC, sent)
        sent, _ = self.run_at(state, other("d", 50000, 16), day=30, hour=13)      # третьего не бывает
        self.assertNotIn(self.TOPIC, sent)

    def test_digest_of_one_flight_only_in_evening_mode(self):
        deals = [deal("a", 89000), other("b", 95000)]
        evening = flight_topic("Турция", "Алматы", 90000, "ru", "e")
        _, state = self.run_at(EMPTY, *deals, day=30)
        sent, _ = self.run_at(state, *deals, day=30, hour=19)
        self.assertNotIn(self.TOPIC, sent)
        self.assertIn(evening, sent)

    def test_flight_above_usual_price_waits_for_digest(self):
        """На маршруте обычно 60 000, а новый рейс за 90 000 — под порог подходит, но не новость."""
        usual = [other("a", 60000, 14), other("b", 61000, 15), other("c", 62000, 16)]
        _, state = self.run_at(EMPTY, *usual, day=30)
        state["topics"] = {}
        fresh = json.dumps(state)                    # состояние хранится в файле — берём его каждый раз заново
        sent, held = self.run_at(json.loads(fresh), *usual, other("d", 90000, 17), day=31)
        self.assertNotIn(self.TOPIC, sent)
        self.assertEqual(held["topics"][self.TOPIC]["held"], ["d"])
        # Вечером один такой рейс тоже не повод писать, а вместе с другим — уже сводка.
        self.assertNotIn(self.TOPIC, self.run_at(held, *usual, other("d", 90000, 17), day=31, hour=19)[0])
        sent, held = self.run_at(json.loads(fresh), *usual, other("d", 90000, 17), other("e", 91000, 18), day=31)
        self.assertNotIn(self.TOPIC, sent)
        self.assertIn(self.TOPIC, self.run_at(held, *usual, other("d", 90000, 17), other("e", 91000, 18), day=31, hour=19)[0])

    def test_last_minute_ticket_does_not_make_others_pricey(self):
        """Билет на сегодня за 20 000 не превращает хорошую цену 60 000 в дорогую."""
        rest = [other("a", 20000, 14), other("b", 90000, 15), other("c", 95000, 16), other("d", 99000, 17)]
        _, state = self.run_at(EMPTY, *rest, day=30)
        state["topics"] = {}
        self.assertIn(self.TOPIC, self.run_at(state, *rest, other("e", 60000, 18), day=31)[0])

    def test_update_does_not_repeat_what_people_saw(self):
        """Обновили сервер: в старом состоянии ещё нет памяти о рейсах."""
        sent, _ = self.run_at({**EMPTY, "seenDeals": ["a"]}, deal("a", 89000), deal("b", 89000))
        self.assertEqual(sent, set())

    def test_buttons_and_memory(self):
        pushes, state, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        self.assertEqual(pushes[0].fcm()["message"]["apns"]["payload"]["aps"]["category"], "DEAL")
        self.assertEqual(list(state["flights"].values()), [[89000, "2026-10-30"]])

    def test_lowest_price(self):
        lows = {"Алматы|Анталия|roundTrip": {f"2026-10-{d}": 99000 for d in range(20, 26)}}
        self.assertEqual(lowest_for(deal("a", 89000), lows, "2026-10-30"), 10)
        self.assertEqual(lowest_for(deal("a", 99000), lows, "2026-10-30"), 0)

    def test_collapse_id_per_deal(self):
        pushes, _, _ = plan(feed(deal("a", 89000)), None, EMPTY, at(12))
        ids = {p.fcm()["message"]["apns"]["headers"]["apns-collapse-id"] for p in pushes}
        self.assertEqual(ids, {"deal-a"})


class Texts(unittest.TestCase):
    def test_deal_ru_and_kk(self):
        self.assertEqual(deal_message(deal("a", 89000), "ru"),
                         ("🇹🇷 Алматы → Анталия, 89 000 ₸",
                          "Вылет 12 ноября, туда-обратно, SCAT."))
        title, body = deal_message(deal("a", 89000), "kk")
        self.assertEqual(title, "🇹🇷 Алматы → Анталья, 89 000 ₸")
        self.assertTrue(body.startswith("Ұшу 12 қараша, барып-қайту"))

    def test_deal_details(self):
        today = date(2026, 11, 11)
        body = deal_message(deal("a", 89000), "ru", today, 9, (4, 95000))[1].replace("\u00a0", " ")
        self.assertEqual(body, "Вылет завтра, 12 ноября, туда-обратно, SCAT. Самая низкая цена за 9 дней. "
                               "Есть ещё 4 даты от 95 000 ₸.")
        self.assertIn("Есть ещё одна дата за", deal_message(deal("a", 89000), "ru", today, 0, (1, 95000))[1])
        self.assertIn("₸-ден бастап", deal_message(deal("a", 89000), "kk", today, 0, (4, 95000))[1])

    def test_kazakh_endings(self):
        self.assertEqual((kk_from("80 ₸"), kk_from("$4 400")), ("80 ₸-ден бастап", "$4 400-дан бастап"))

    def test_tour_dates_like_app(self):
        t = {"departure": "2026-11-12", "returnDate": "2026-11-19"}
        self.assertEqual(tour_dates(t, "ru"), "с 12 по 19 ноября")
        self.assertEqual(tour_dates({**t, "explicitYear": True}, "ru"), "с 12 по 19 ноября 2026")
        self.assertEqual(tour_dates({"departure": "2026-11-20", "returnDate": "2026-12-02"}, "ru"),
                         "с 20 ноября по 2 декабря")
        self.assertEqual(tour_dates(t, "kk"), "12–19 қараша")

    def test_tour_message(self):
        title, body = tour_message({"id": "9", "title": "Япония, Южная Корея", "flags": ["🇯🇵", "🇰🇷"],
                                    "departure": "2027-04-03", "nights": 7,
                                    "priceFrom": 1690000, "currency": "₸"}, "ru")
        self.assertEqual(title, "🇯🇵🇰🇷 Новый авторский тур: Япония, Южная Корея")
        self.assertEqual(body, "с 3 по 10 апреля · от 1 690 000 ₸ за человека")


class Tours(unittest.TestCase):
    TOUR = {"id": "15", "title": "Исландия", "flags": ["🇮🇸"], "departure": "2027-02-07",
            "nights": 9, "priceFrom": 3000, "currency": "$"}

    def test_new_tour_goes_to_both_languages(self):
        pushes, state, _ = plan(None, {"tours": [self.TOUR]}, EMPTY, at(12))
        self.assertEqual(sorted(p.topics[0] for p in pushes), ["tours_kk", "tours_ru"])
        self.assertEqual(pushes[0].data, {"signatureID": "15"})
        self.assertEqual(state["seenTours"], ["15"])

    def test_one_tour_per_run(self):
        second = {**self.TOUR, "id": "16", "title": "Бразилия"}
        pushes, state, _ = plan(None, {"tours": [self.TOUR, second]}, EMPTY, at(12))
        self.assertEqual(len(pushes), 2)
        pushes, state, _ = plan(None, {"tours": [self.TOUR, second]}, state, at(12))
        self.assertEqual(len(pushes), 2)
        self.assertIn("Бразилия", pushes[0].title)

    def test_sold_out_tour_is_silent(self):
        pushes, state, _ = plan(None, {"tours": [{**self.TOUR, "isSoldOut": True}]}, EMPTY, at(12))
        self.assertEqual(pushes, [])
        self.assertEqual(state["seenTours"], ["15"])

    def test_tour_at_night_waits(self):
        pushes, state, _ = plan(None, {"tours": [self.TOUR]}, EMPTY, at(3))
        self.assertEqual(pushes, [])
        self.assertEqual(state["seenTours"], [])


if __name__ == "__main__":
    unittest.main()
