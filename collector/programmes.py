"""Программы авторских туров из Google Таблицы.

Таблица — отдельная, только для приложения: одна строка на тур.
    Тур | Пост в Telegram | Программа | Что увидим
«Что увидим» — по пункту на строку, можно со значком: «🎭 Карнавал в Рио-де-Жанейро».
Другие колонки, если они есть, в приложение не попадают.
По ссылке на пост программа понимает, к какому туру относится строка. Текст программы
вставляют как есть, одним куском: «13 февраля: Рио-де-Жанейро.» и ниже описание дня.

Ссылка на таблицу — в sources.json, поле programmesSheet. Доступ к таблице:
«Все, у кого есть ссылка — читатель». Рабочую таблицу с ценами и расчётами сюда не подключать.
"""
from __future__ import annotations

import csv
import io
import re
import urllib.request

_MONTHS = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
# «13 февраля: Рио», «1-3 апреля», «8 января — Куала-Лумпур», «22 февраля  Буэнос-Айрес › Эль-Калафате»
_DATE_DAY = re.compile(
    rf"^(?P<d1>\d{{1,2}})(?:\s*[-–—]\s*(?P<d2>\d{{1,2}}))?\s+(?P<month>{_MONTHS})\b\s*[:.—–-]?\s*(?P<rest>.*)$",
    re.IGNORECASE)
# «День 1 — Шанхай (4 марта 2027 год)», «День 1 (20 марта): Прибытие в Прагу», «День 5»
_NUMBER_DAY = re.compile(r"^день\s+(?P<n>\d{1,2})\b\s*(?P<rest>.*)$", re.IGNORECASE)
_IN_BRACKETS = re.compile(rf"\((\d{{1,2}}\s+(?:{_MONTHS}))(?:\s+\d{{4}}(?:\s*г(?:од|\.)?)?)?\)", re.IGNORECASE)
_NOTE = re.compile(r"^(?:важная информация|примечание|внимание)\b\s*[:.—–-]?\s*", re.IGNORECASE)
_POST = re.compile(r"t\.me/(?:s/)?[\w+]+/(\d+)")


def _capital(s: str) -> str:
    return s[:1].upper() + s[1:]


def _place(raw: str) -> tuple[str, str]:
    """«Лима. Посвятим день…» → («Лима», «Посвятим день…»); стрелки приводим к одному виду."""
    raw = raw.strip(" :—–-")
    head, _, tail = raw.partition(". ")
    # «Токио. (Вылет 22 марта)» — скобка уходит в описание; «Игуасу (Аргентина)» остаётся в названии.
    tail = re.sub(r"^\(([^()]*)\)\.?$", r"\1", tail.strip())
    head = re.sub(r"\s*(?:›|→|->|>)\s*", " → ", head)
    return _capital(re.sub(r"\s{2,}", " ", head).strip(" .:")), tail.strip()


def _body(lines: list[str]) -> str:
    """Строки дня → аккуратный текст: с большой буквы, с точкой, без повтора «ночь в Лондоне»."""
    out: list[str] = []
    for line in lines:
        s = re.sub(r"\s{2,}", " ", line).strip(" -•")
        if not s:
            continue
        s = _capital(s)
        if s[-1] not in ".!?…:)":
            s += "."
        if out and out[-1].lower().endswith(s.lower()):
            continue
        out.append(s)
    return "\n".join(out)


def parse_programme(text: str) -> tuple[list[dict], str | None]:
    """Текст программы → [{"title": "13 февраля · Рио-де-Жанейро", "text": "…"}], примечание."""
    days: list[dict] = []
    note: list[str] = []
    in_note = False
    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        m = _DATE_DAY.match(line)
        n = None if m else _NUMBER_DAY.match(line)
        if m or n:
            in_note = False
            if m:
                first = str(int(m.group("d1")))
                span = f"{first}–{int(m.group('d2'))}" if m.group("d2") else first
                label, rest = f"{span} {m.group('month').lower()}", m.group("rest")
            else:
                rest = n.group("rest")
                dated = _IN_BRACKETS.search(rest)
                label = dated.group(1).lower() if dated else f"День {n.group('n')}"
                rest = _IN_BRACKETS.sub("", rest)
            place, tail = _place(rest)
            days.append({"title": f"{label} · {place}" if place else label, "lines": [tail] if tail else []})
        elif _NOTE.match(line):
            in_note = True
            note.append(_capital(_NOTE.sub("", line)))
        elif in_note:
            note.append(line)
        elif days:
            days[-1]["lines"].append(line)
    result = [{"title": d["title"], "text": _body(d["lines"])} for d in days]
    return result, " ".join(x for x in note if x).strip() or None


def parse_sheet(text: str) -> dict[str, dict]:
    """CSV таблицы → {"86": {"programme": […], "programmeNote": …, "highlights": […]}} по номеру поста."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {}
    head = [c.strip().lower() for c in rows[0]]

    def column(*words: str) -> int | None:
        return next((i for i, name in enumerate(head) if any(w in name for w in words)), None)

    post, prog, sights = column("пост", "telegram"), column("программа"), column("увидим")
    if post is None or prog is None:
        raise ValueError("в первой строке таблицы нет колонок «Пост в Telegram» и «Программа»")

    def cell(row: list[str], i: int | None) -> str:
        return row[i] if i is not None and i < len(row) else ""

    result: dict[str, dict] = {}
    for row in rows[1:]:
        m = _POST.search(cell(row, post))
        if not m:
            continue
        days, note = parse_programme(cell(row, prog))
        points = [line.strip(" -•") for line in cell(row, sights).split("\n")]
        result[m.group(1)] = {"programme": days or None, "programmeNote": note,
                              "highlights": [p for p in points if p] or None}
    return result


def sheet_csv_url(link: str) -> str | None:
    m = re.search(r"/spreadsheets/d/([\w-]+)", link or "")
    if not m:
        return None
    gid = re.search(r"[#?&]gid=(\d+)", link)
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv&gid={gid.group(1) if gid else 0}"


def load_programmes(link: str) -> dict[str, dict] | None:
    """Скачивает таблицу. None — не получилось: тогда остаются прежние программы."""
    url = sheet_csv_url(link)
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=25) as r:
            if "csv" not in (r.headers.get("Content-Type") or ""):
                raise ValueError("таблица закрыта — откройте доступ «Все, у кого есть ссылка — читатель»")
            return parse_sheet(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001 — таблица не должна мешать турам
        print(f"Программы туров: таблица не прочитана — {e}")
        return None


FIELDS = ("programme", "programmeNote", "highlights")


def apply_programmes(tours: list[dict], previous: dict[str, dict], sheet: dict[str, dict] | None) -> int:
    """Дописывает программы в туры. Если таблица не открылась — берёт их из прежнего файла."""
    count = 0
    for tour in tours:
        source = previous.get(tour["id"], {}) if sheet is None else sheet.get(tour["id"], {})
        for field in FIELDS:
            value = source.get(field)
            # Написанное в самом посте важнее таблицы.
            if value and not tour.get(field):
                tour[field] = value
        count += bool(source.get("programme"))
    return count
