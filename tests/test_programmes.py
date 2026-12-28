"""Программы туров из таблицы: все виды записи дней, которые встречаются на самом деле."""
import asyncio
import csv
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import signature_collect as sc  # noqa: E402
from programmes import apply_programmes, parse_programme, parse_sheet, sheet_csv_url  # noqa: E402
from signature_parser import parse, parse_dates  # noqa: E402


def titles(text):
    return [d["title"] for d in parse_programme(text)[0]]


class Days(unittest.TestCase):
    def test_all_heading_styles(self):
        for line, title in {
            "7 января — Куала-Лумпур": "7 января · Куала-Лумпур",
            "11 февраля: Сан-Паулу.": "11 февраля · Сан-Паулу",
            "17 февраля: Игуасу (Аргентина).": "17 февраля · Игуасу (Аргентина)",
            "22 февраля  Буэнос-Айрес › Эль-Калафате.": "22 февраля · Буэнос-Айрес → Эль-Калафате",
            "20 марта: Кейптаун › Мыс Доброй Надежды › Кейптаун.":
                "20 марта · Кейптаун → Мыс Доброй Надежды → Кейптаун",
            "28 марта: Киото + Нара.": "28 марта · Киото + Нара",
            "02 апреля: Алматы.": "2 апреля · Алматы",
            "1-3 апреля": "1–3 апреля",
            "31 марта": "31 марта",
            "День 5": "День 5",
            "День 1 — Шанхай (4 марта 2027 год)": "4 марта · Шанхай",
        }.items():
            self.assertEqual(titles(line), [title], line)

    def test_text_in_the_same_paragraph(self):
        days, _ = parse_programme("20 ноября: Алматы → Сантьяго. Вылет из Алматы.\n"
                                  "27 ноября: Лима. Посвятим день знакомству с Лимой: прогуляемся.")
        self.assertEqual(days, [
            {"title": "20 ноября · Алматы → Сантьяго", "text": "Вылет из Алматы."},
            {"title": "27 ноября · Лима", "text": "Посвятим день знакомству с Лимой: прогуляемся."}])

    def test_note_in_brackets_goes_to_text(self):
        days, _ = parse_programme("23 марта: Токио. (Вылет 22 марта)\nзаселяемся в отель")
        self.assertEqual(days[0], {"title": "23 марта · Токио", "text": "Вылет 22 марта.\nЗаселяемся в отель."})

    def test_blank_lines_inside_a_day_and_repeated_night(self):
        days, _ = parse_programme("2 февраля — Стамбул\nВесь день гуляем.\n\nВечером матч\n\n3 февраля — Стамбул\n"
                                  "Отдыхаем, ночь в Стамбуле.\nНочь в Стамбуле.")
        self.assertEqual([d["text"] for d in days],
                         ["Весь день гуляем.\nВечером матч.", "Отдыхаем, ночь в Стамбуле."])

    def test_ordinary_line_starting_with_the_word_day_is_not_a_day(self):
        days, _ = parse_programme("24 августа: Торонто.\nДень будет посвободнее.")
        self.assertEqual(len(days), 1)

    def test_important_note_is_separate(self):
        days, note = parse_programme("18 ноября — Казахстан\nДень прилёта.\n\nВажная информация: дни могут меняться.")
        self.assertEqual(days[0]["text"], "День прилёта.")
        self.assertEqual(note, "Дни могут меняться.")

    def test_empty(self):
        self.assertEqual(parse_programme(""), ([], None))


class Sheet(unittest.TestCase):
    def sheet(self, *rows):
        out = io.StringIO()
        csv.writer(out).writerows([["Тур", "Пост в Telegram", "Программа",
                                    "Одноместный номер (доплата)", "Рейсы"], *rows])
        return parse_sheet(out.getvalue())

    def test_row_is_matched_by_post(self):
        got = self.sheet(["Бразилия", "https://t.me/sweatberry_app/86", "11 февраля: Сан-Паулу.\nПрилёт.",
                          "Короткий тур: 100 000 ₸\nДлинный тур: 250 000 ₸",
                          "Без Патагонии: https://avs.io/6ELUH\nhttps://avs.io/6reau"],
                         ["Ещё не опубликован", "", "1 мая: Рим.", "", ""])
        self.assertEqual(list(got), ["86"])
        self.assertEqual(got["86"]["programme"], [{"title": "11 февраля · Сан-Паулу", "text": "Прилёт."}])
        # Доплата и рейсы из таблицы в приложение не идут.
        self.assertEqual(set(got["86"]), {"programme", "programmeNote", "highlights"})
        self.assertIsNone(got["86"]["highlights"])

    def test_sights_one_per_line(self):
        out = io.StringIO()
        csv.writer(out).writerows([["Тур", "Пост в Telegram", "Программа", "Что увидим"],
                                   ["Бразилия", "https://t.me/sweatberry_app/86", "", "🎭 Карнавал в Рио\n\n- Водопады Игуасу "]])
        self.assertEqual(parse_sheet(out.getvalue())["86"]["highlights"], ["🎭 Карнавал в Рио", "Водопады Игуасу"])

    def test_wrong_header_is_an_error(self):
        with self.assertRaises(ValueError):
            parse_sheet("a,b\n1,2\n")

    def test_csv_link(self):
        self.assertEqual(sheet_csv_url("https://docs.google.com/spreadsheets/d/AbC-1_2/edit?gid=5#gid=5"),
                         "https://docs.google.com/spreadsheets/d/AbC-1_2/export?format=csv&gid=5")
        self.assertIsNone(sheet_csv_url("не ссылка"))


class Apply(unittest.TestCase):
    day = [{"title": "1 мая · Рим", "text": ""}]

    def test_sheet_unavailable_keeps_previous(self):
        tours = [{"id": "1"}]
        apply_programmes(tours, {"1": {"programme": self.day}}, None)
        self.assertEqual(tours[0]["programme"], self.day)

    def test_removed_from_sheet_disappears(self):
        tours = [{"id": "1", "programme": None}]
        apply_programmes(tours, {"1": {"programme": self.day}}, {})
        self.assertIsNone(tours[0]["programme"])

    def test_programme_from_post_wins(self):
        own = [{"title": "День 1", "text": "свой"}]
        tours = [{"id": "1", "programme": own}]
        apply_programmes(tours, {}, {"1": {"programme": self.day}})
        self.assertEqual(tours[0]["programme"], own)


class YearFromPost(unittest.TestCase):
    def test_started_tour_does_not_move_to_next_year(self):
        start, _ = parse_dates("25 декабря - 5 января", date(2026, 11, 2))
        self.assertEqual(start, date(2026, 12, 25))


class PostDetails(unittest.TestCase):
    POST = ("Летим на концерт в Абу-Даби! 🇰🇿🇦🇪\n\nПолетели с нами!\n\nДаты: с 6 по 10 мая 2027\n"
            "Стоимость: 690 000 ₸\n\n💸\nПредоплата: 300 000 ₸")

    def test_home_flag_is_not_a_destination(self):
        tour = parse(self.POST, date(2026, 12, 18), "1").tour
        self.assertEqual((tour["country"], tour["countries"], tour["flags"]), ("ОАЭ", ["ОАЭ"], ["🇦🇪"]))

    def test_prepayment_under_lonely_emoji_is_not_a_story(self):
        tour = parse(self.POST, date(2026, 12, 18), "1").tour
        self.assertEqual(tour["prepayment"], "300 000 ₸")
        self.assertNotIn("Предоплата", (tour["description"] or "") + (tour["summary"] or ""))

    def test_variant_name_without_flags(self):
        tour = parse("🇹🇷 Суперкубок\n\nТур с 1 полуфиналом\n🗓️ Даты: с 1 по 5 февраля\n💵 Стоимость: 990 000 ₸\n\n"
                     "Тур с 2 полуфиналами\n🗓️ Даты: с 1 по 5 февраля\n💵 Стоимость: 1 290 000 ₸",
                     date(2026, 11, 2), "1").tour
        self.assertEqual([v["route"] for v in tour["variants"]], ["Тур с 1 полуфиналом", "Тур с 2 полуфиналами"])

    def test_trip_inside_kazakhstan_stays(self):
        tour = parse("🇰🇿 Алтай\n\nДаты: с 6 по 10 мая 2027\nСтоимость: 90 000 ₸", date(2026, 12, 18), "1").tour
        self.assertEqual(tour["countries"], ["Казахстан"])


class WholeCollector(unittest.TestCase):
    """Весь путь: пост в канале + строка таблицы → программа в signature.json."""

    def test_programme_reaches_the_app_and_survives_closed_sheet(self):
        when = datetime(2026, 12, 18, tzinfo=timezone.utc)
        text = "🇮🇹 Италия\n\nДаты: с 6 по 10 мая 2027\nСтоимость: 690 000 ₸"
        post = NS(id=5, message=text, date=when, grouped_id=None, reply_to=None, photo=None, document=None, file=None)

        class Client:
            async def iter_messages(self, entity, limit=None):
                yield post

        async def resolve(client, source):
            return NS(username="sweatberry_app")

        config = {"signatureChannel": "https://t.me/sweatberry_app", "programmesSheet": "таблица"}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with patch.multiple(sc, OUTPUT=tmp / "s.json", STATE=tmp / "state.json", PHOTOS=tmp / "p",
                                THUMBS=tmp / "p/t", notify=lambda text: None):
                for sheet in ({"5": {"programme": Apply.day}}, None):       # открыта, затем недоступна
                    with patch.object(sc, "load_programmes", lambda link: sheet):
                        asyncio.run(sc.collect_signature(Client(), config, when, resolve))
                    tour = json.loads((tmp / "s.json").read_text("utf-8"))["tours"][0]
                    self.assertEqual(tour["programme"], Apply.day)


if __name__ == "__main__":
    unittest.main()
