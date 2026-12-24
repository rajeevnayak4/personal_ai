"""Natural-language task entry ("remind me tomorrow at 9 to call the dentist").

The parser works without the model and gives the same answer every time.
It returns what it understood (title, date, time, repetition, priority,
project, reminder) together with the pieces of text each came from and
warnings for anything it had to assume. The app shows that preview before
saving, so an ambiguous phrase is never silently turned into a wrong date.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WD_SHORT = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
RRULE_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
DAY_PARTS = {"morning": time(9), "afternoon": time(14), "evening": time(18), "tonight": time(20), "night": time(20)}

_WD = "|".join(WEEKDAYS)
_WD_ANY = _WD + "|" + "|".join(sorted(WD_SHORT, key=len, reverse=True))
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
_ORD = r"(\d{1,2})(?:st|nd|rd|th)?"
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
              "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
              "forty-five": 45, "half an": 0.5}
_NUM = r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|forty-five|half an)"


@dataclass
class Parsed:
    title: str
    due_date: date | None = None
    due_time: time | None = None
    recurrence: str | None = None          # RRULE (RFC 5545 subset)
    recurrence_text: str | None = None
    priority: str = "none"
    project: str | None = None
    remind: bool = False
    reminder_at: datetime | None = None
    estimate_minutes: int | None = None
    matched: list[dict] = field(default_factory=list)   # [{"text", "meaning"}]
    warnings: list[str] = field(default_factory=list)

    @property
    def due_at(self) -> datetime | None:
        return None if self.due_date is None or self.due_time is None else datetime.combine(self.due_date, self.due_time)


def _num(token: str) -> float:
    return float(token) if token[0].isdigit() else float(_NUM_WORDS[token.lower()])


def _fmt_time(t: time) -> str:
    return t.strftime("%-I:%M %p").lower().replace(":00 ", " ") if t.minute == 0 else t.strftime("%-I:%M %p").lower()


def _fmt_date(d: date) -> str:
    return d.strftime("%A %-d %B") + (f" {d.year}" if d.year != date.today().year else "")


def _next_weekday(today: date, wd: int, include_today: bool) -> date:
    delta = (wd - today.weekday()) % 7
    if delta == 0 and not include_today:
        delta = 7
    return today + timedelta(days=delta)


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


class _Text:
    """The input with recognised pieces cut out, keeping a record of each."""

    def __init__(self, text: str):
        self.text = text
        self.matched: list[dict] = []

    def take(self, pattern: str, meaning=None, flags=re.I):
        m = re.search(pattern, self.text, flags)
        if not m:
            return None
        piece = m.group(0).strip()
        self.text = (self.text[:m.start()] + " " + self.text[m.end():]).strip()
        self.matched.append({"text": piece, "meaning": meaning, "_m": m})
        return m

    def describe(self, meaning: str) -> None:
        self.matched[-1]["meaning"] = meaning


def _parse_time(m, warnings: list[str], ambiguous: list[str] | None = None) -> time:
    raw = m.group(0).strip()
    h = int(m.group("h"))
    minute = int(m.group("m") or 0)
    ap = (m.group("ap") or "").lower().replace(".", "")
    if ap:
        if not 1 <= h <= 12:
            raise ValueError
        h = h % 12 + (12 if ap.startswith("p") else 0)
    elif 1 <= h <= 11:
        # No am/pm: 1-6 are far more often afternoon. 7-11 is decided by the caller
        # (the next one to come, or pm for evening plans); it says what it chose.
        if h <= 6:
            h += 12
        if ambiguous is not None:
            ambiguous.append(raw)
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        raise ValueError
    return time(h, minute)


TIME_RE = (r"\b(?:at|@|by|from)?\s*(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)(?![a-z])"
           r"|\b(?:at|@|by)\s+(?P<h2>\d{1,2})(?::(?P<m2>\d{2}))?\b(?!\s*(?:%|st|nd|rd|th|days?|weeks?|months?|"
           r"hours?|mins?|minutes?|/|-|" + _MON + r"))"
           r"|\b(?P<h3>[01]?\d|2[0-3]):(?P<m3>[0-5]\d)\b")


class _Groups:
    def __init__(self, raw: str, h: str, minute: str | None, ap: str | None):
        self._d = {0: raw, "h": h, "m": minute, "ap": ap}

    def group(self, key):
        return self._d[key]


def _match_time(m: re.Match, warnings: list[str], ambiguous: list[str]) -> time:
    if m.group("h"):
        return _parse_time(_Groups(m.group(0), m.group("h"), m.group("m"), m.group("ap")), warnings, ambiguous)
    if m.group("h2"):
        return _parse_time(_Groups(m.group(0), m.group("h2"), m.group("m2"), None), warnings, ambiguous)
    return _parse_time(_Groups(m.group(0), m.group("h3"), m.group("m3"), None), warnings, ambiguous)


def parse(text: str, now: datetime, default_reminder_time: time = time(9), day_first: bool = True) -> Parsed:
    original = " ".join(text.split())
    t = _Text(original)
    warnings: list[str] = []
    today = now.date()
    due_date: date | None = None
    due_time: time | None = None
    rrule: str | None = None
    rtext: str | None = None
    remind = False
    priority = "none"
    project = None
    estimate = None
    explicit_relative: datetime | None = None

    # ---- intent prefix ----------------------------------------------------
    if t.take(r"^(?:please\s+|can you\s+|could you\s+)?(?:remind me|don't let me forget|dont let me forget|"
              r"set a reminder)(?:\s+(?:to|about|that|of))?\b", "reminder"):
        remind = True
    else:
        t.take(r"^(?:please\s+)?(?:add (?:a )?(?:task|to-?do)(?: to)?|todo:|to-?do:|task:|i need to|i have to|"
               r"i must)\s*", "task")
    if t.take(r"\b(?:and )?remind me\b", "reminder"):
        remind = True

    # ---- priority, project, estimate ----------------------------------------
    for pattern, level in ((r"(?:^|\s)(?:!high|!h|!!!|p1)\b", "high"), (r"(?:^|\s)(?:!medium|!med|!m|!!|p2)\b", "medium"),
                           (r"(?:^|\s)(?:!low|!l|p3)\b", "low"), (r"\b(?:high|top) priority\b", "high"),
                           (r"\bmedium priority\b", "medium"), (r"\blow priority\b", "low"),
                           (r"(?:^|\s)(?:urgent(?:ly)?|asap)\s*[!.]*$", "high"), (r"^(?:urgent|asap)[:!,]?\s+", "high")):
        if t.take(pattern, f"priority: {level}"):
            priority = level
            break
    m = t.take(r"(?:^|\s)#([\w][\w-]{0,60})")
    if m:
        project = m.group(1).replace("-", " ").replace("_", " ")
        t.describe(f"project: {project}")
    m = t.take(r"(?:\bfor|\btakes?|~)\s*" + _NUM + r"\s*(hours?|hrs?|h|minutes?|mins?|m)\b")
    if m:
        n = _num(m.group(1))
        estimate = int(round(n * 60 if m.group(2).lower().startswith("h") else n))
        t.describe(f"takes about {estimate} min")

    # ---- repetition ---------------------------------------------------------
    m = t.take(r"\bevery\s+(other\s+)?(" + _WD_ANY + r")(?:s)?((?:\s*(?:,|and|&)\s*(?:" + _WD_ANY + r")s?)*)\b")
    if m:
        names = [m.group(2)] + re.findall(_WD_ANY, m.group(3) or "", re.I)
        days = sorted({WEEKDAYS.index(n.lower()) if n.lower() in WEEKDAYS else WD_SHORT[n.lower()] for n in names})
        interval = 2 if m.group(1) else 1
        rrule = f"FREQ=WEEKLY;{f'INTERVAL={interval};' if interval > 1 else ''}BYDAY={','.join(RRULE_DAYS[d] for d in days)}"
        names_ = [WEEKDAYS[d].title() for d in days]
        joined = names_[0] if len(names_) == 1 else ", ".join(names_[:-1]) + " and " + names_[-1]
        rtext = ("every other " if interval == 2 else "every ") + joined
    else:
        m = t.take(r"\b(?:every\s+(?:week\s?day|workday)|on\s+weekdays|weekdays)\b")
        if m:
            rrule, rtext = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "every weekday"
        elif t.take(r"\bevery\s+weekend\b|\bon\s+weekends\b"):
            rrule, rtext = "FREQ=WEEKLY;BYDAY=SA,SU", "every weekend"
        else:
            m = t.take(r"\bevery\s+(other\s+|\d+\s+)?(day|week|fortnight|month|year)s?\b"
                       r"|\b(daily|weekly|fortnightly|monthly|yearly|annually)\b"
                       r"|\bevery\s+(morning|evening|night)\b")
            if m:
                if m.group(4):
                    rrule, rtext = "FREQ=DAILY", f"every {m.group(4).lower()}"
                    due_time = DAY_PARTS[m.group(4).lower()]
                else:
                    word = (m.group(2) or m.group(3)).lower()
                    lead = (m.group(1) or "").strip().lower()
                    n = 2 if lead == "other" else int(lead) if lead.isdigit() else 1
                    said_other = lead == "other"
                    freq = {"day": "DAILY", "daily": "DAILY", "week": "WEEKLY", "weekly": "WEEKLY",
                            "fortnight": "WEEKLY", "fortnightly": "WEEKLY", "month": "MONTHLY", "monthly": "MONTHLY",
                            "year": "YEARLY", "yearly": "YEARLY", "annually": "YEARLY"}[word]
                    if word.startswith("fortnight"):
                        n *= 2
                    if n < 1 or n > 365:
                        n = 1
                    rrule = f"FREQ={freq}" + (f";INTERVAL={n}" if n > 1 else "")
                    unit = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}[freq]
                    rtext = f"every {unit}" if n == 1 else f"every other {unit}" if said_other else f"every {n} {unit}s"
                    if freq == "MONTHLY":
                        mm = t.take(r"\b(?:on\s+)?the\s+" + _ORD + r"\b")
                        if mm:
                            day = int(mm.group(1))
                            if 1 <= day <= 31:
                                rrule += f";BYMONTHDAY={day}"
                                rtext += f" on the {day}{_suffix(day)}"
                                t.describe(f"on day {day}")
                                due_date = _next_monthday(today, day)
    if rrule:
        for item in t.matched:
            if item["meaning"] is None:
                item["meaning"] = f"repeats {rtext}"

    # ---- relative times ("in 2 hours") --------------------------------------
    m = t.take(r"\bin\s+" + _NUM + r"\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\b")
    if m:
        n = _num(m.group(1))
        unit = m.group(2).lower()
        if unit.startswith("min") or unit.startswith("h"):
            explicit_relative = now + timedelta(minutes=n * (60 if unit.startswith("h") else 1))
            due_date, due_time = explicit_relative.date(), explicit_relative.time().replace(second=0, microsecond=0)
        elif unit.startswith("day"):
            due_date = today + timedelta(days=int(n))
        elif unit.startswith("week"):
            due_date = today + timedelta(weeks=int(n))
        else:
            due_date = _add_months(today, int(n))
        t.describe("in " + m.group(1) + " " + unit)

    # ---- dates --------------------------------------------------------------
    tonight = False
    ambiguous: list[str] = []
    date_given = due_date is not None or rrule is not None
    if due_date is None:
        if t.take(r"(?:\b(?:on|by|for|until)\s+)?\btonight\b", "today, evening"):
            due_date, tonight = today, True
        else:
            due_date = _take_date(t, today, warnings, day_first)
    # ---- times (an explicit time wins over "every morning") ------------------
    if explicit_relative is None:
        m = t.take(r"\b(?:at\s+)?(noon|midday|midnight)\b")
        if m:
            due_time = time(12) if m.group(1).lower() in ("noon", "midday") else time(0)
            t.describe(_fmt_time(due_time))
        else:
            m = re.search(TIME_RE, t.text, re.I)
            if m:
                try:
                    due_time = _match_time(m, warnings, ambiguous)
                    t.text = (t.text[:m.start()] + " " + t.text[m.end():]).strip()
                    t.matched.append({"text": m.group(0).strip(), "meaning": _fmt_time(due_time)})
                except ValueError:
                    warnings.append(f"“{m.group(0).strip()}” isn't a valid time, so it was left in the title.")
        if due_time is None:
            m = t.take(r"\b(?:in the |this )?(morning|afternoon|evening|night)\b")
            if m:
                due_time = DAY_PARTS[m.group(1).lower()]
                t.describe(f"{m.group(1).lower()} ({_fmt_time(due_time)})")
        if due_time is None and tonight:
            due_time = DAY_PARTS["tonight"]
    date_given = date_given or (due_date is not None and not tonight)
    if ambiguous and due_time is not None:
        raw = ambiguous[0]
        evening = re.search(r"\b(dinner|supper|drinks|party|evening|tonight|movie|concert|date night|pub)\b",
                            original, re.I)
        if due_time.hour < 12 and (evening or tonight):
            due_time = due_time.replace(hour=due_time.hour + 12)
            warnings.append(f"“{raw}” has no am/pm; read as {_fmt_time(due_time)} (an evening plan).")
        elif due_time.hour < 12 and not date_given and due_time <= now.time() \
                and due_time.replace(hour=due_time.hour + 12) > now.time():
            due_time = due_time.replace(hour=due_time.hour + 12)
            warnings.append(f"“{raw}” has no am/pm; read as {_fmt_time(due_time)} today, the next {raw.split()[-1]}.")
        else:
            warnings.append(f"“{raw}” has no am/pm, so it was read as {_fmt_time(due_time)}.")
        for item in t.matched:  # keep the "how it was read" chip in step with the guess
            if item["text"] == raw:
                item["meaning"] = _fmt_time(due_time)

    # ---- fill in the gaps, saying what was assumed ---------------------------
    if rrule and due_date is None:
        from .recurrence import first
        due_date = first(rrule, today, due_time, now)
    if due_time is not None and due_date is None:
        if due_time > now.time():
            due_date = today
        else:
            due_date = today + timedelta(days=1)
            warnings.append(f"{_fmt_time(due_time)} has already passed today, so it's set for tomorrow.")
    if due_date is not None and due_date < today:
        warnings.append(f"{_fmt_date(due_date)} is in the past.")

    reminder_at = None
    if remind:
        if due_date is None:
            warnings.append("No date or time was given, so no reminder is set. Add one, e.g. “tomorrow at 9”.")
        else:
            at = datetime.combine(due_date, due_time or default_reminder_time, tzinfo=now.tzinfo)
            if due_time is None:
                warnings.append(f"No time was given; you'll be reminded at {_fmt_time(default_reminder_time)}.")
            if explicit_relative is not None:
                at = explicit_relative.replace(second=0, microsecond=0)
            if at <= now:
                warnings.append("That reminder time has already passed.")
            reminder_at = at

    title = _clean_title(t.text) or original
    return Parsed(title=title, due_date=due_date, due_time=due_time, recurrence=rrule, recurrence_text=rtext,
                  priority=priority, project=project, remind=remind, reminder_at=reminder_at,
                  estimate_minutes=estimate,
                  matched=[{"text": x["text"], "meaning": x["meaning"]} for x in t.matched if x["meaning"]],
                  warnings=warnings)


def _suffix(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _next_monthday(today: date, day: int) -> date:
    d = today
    for _ in range(14):
        last = calendar.monthrange(d.year, d.month)[1]
        if day <= last:
            cand = date(d.year, d.month, day)
            if cand >= today:
                return cand
        d = _add_months(date(d.year, d.month, 1), 1)
    return today


def _take_date(t: _Text, today: date, warnings: list[str], day_first: bool) -> date | None:
    pre = r"(?:\b(?:on|by|due|before|for|until)\s+)?"
    m = t.take(pre + r"\b(?:the\s+)?day after tomorrow\b")
    if m:
        d = today + timedelta(days=2)
        t.describe(_fmt_date(d))
        return d
    m = t.take(pre + r"\b(today|tomorrow|tmrw|tmr|tomorow)\b")
    if m:
        d = today if m.group(1).lower() == "today" else today + timedelta(days=1)
        t.describe(_fmt_date(d))
        return d
    short = "|".join(sorted(WD_SHORT, key=len, reverse=True))
    m = (t.take(pre + r"\b(this|next|coming)?\s*(" + _WD + r")\b(?!\s*(?:,|and|&))")
         or t.take(r"\b(?:(?:on|by|due|before)\s+|(this|next|coming)\s+)(" + short + r")\b(?!\s*(?:,|and|&))"))
    if m:
        name = m.group(2).lower()
        wd = WEEKDAYS.index(name) if name in WEEKDAYS else WD_SHORT[name]
        which = (m.group(1) or "").lower()
        d = _next_weekday(today, wd, include_today=which == "this")
        if which == "next":
            warnings.append(f"“{m.group(0).strip()}” read as the coming {WEEKDAYS[wd].title()}, {_fmt_date(d)}. "
                            "Change the date if you meant the week after.")
        t.describe(_fmt_date(d))
        return d
    m = t.take(pre + r"\b(next|this)\s+(week|month|weekend)\b")
    if m:
        which, unit = m.group(1).lower(), m.group(2).lower()
        if unit == "week":
            d = _next_weekday(today, 0, False) if which == "next" else today
        elif unit == "weekend":
            d = _next_weekday(today, 5, include_today=True)
            if which == "next" and today.weekday() < 5:
                d += timedelta(days=7)
        else:
            d = _add_months(date(today.year, today.month, 1), 1) if which == "next" else today
        t.describe(_fmt_date(d))
        return d
    m = t.take(pre + r"\b(?:the\s+)?end of (?:the\s+)?(week|month|year)\b")
    if m:
        unit = m.group(1).lower()
        if unit == "week":
            d = _next_weekday(today, 4, include_today=True)
        elif unit == "month":
            d = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
        else:
            d = date(today.year, 12, 31)
        t.describe(_fmt_date(d))
        return d
    # 14 March [2027] | 14th of March | March 14[, 2027]
    m = t.take(pre + r"\b" + _ORD + r"\s+(?:of\s+)?(" + _MON + r")\.?(?:,?\s+(\d{4}))?\b")
    if m:
        return _dated(t, today, int(m.group(1)), MONTHS[m.group(2).lower()], m.group(3), warnings)
    m = t.take(pre + r"\b(" + _MON + r")\.?\s+" + _ORD + r"(?:,?\s+(\d{4}))?\b")
    if m:
        return _dated(t, today, int(m.group(2)), MONTHS[m.group(1).lower()], m.group(3), warnings)
    m = t.take(pre + r"\b(\d{4})-(\d{2})-(\d{2})\b")
    if m:
        return _dated(t, today, int(m.group(3)), int(m.group(2)), m.group(1), warnings)
    m = t.take(pre + r"\b(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?\b")
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        day, month = (a, b) if day_first else (b, a)
        year = m.group(3)
        if year and len(year) == 2:
            year = "20" + year
        if a <= 12 and b <= 12 and a != b:
            warnings.append(f"“{m.group(0).strip()}” read as {'day/month' if day_first else 'month/day'}.")
        return _dated(t, today, day, month, year, warnings)
    m = t.take(r"\b(?:on|by)\s+the\s+" + _ORD + r"\b")
    if m:
        day = int(m.group(1))
        if 1 <= day <= 31:
            d = _next_monthday(today, day)
            t.describe(_fmt_date(d))
            return d
    return None


def _dated(t: _Text, today: date, day: int, month: int, year: str | None, warnings: list[str]) -> date | None:
    try:
        d = date(int(year) if year else today.year, month, day)
    except ValueError:
        warnings.append(f"“{t.matched[-1]['text']}” isn't a real date, so it was left in the title.")
        t.text = t.text + " " + t.matched.pop()["text"]
        return None
    if not year and d < today:
        d = date(d.year + 1, month, day)
    t.describe(_fmt_date(d))
    return d


def _clean_title(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,;:-–")
    # Leftover joining words at either end: "call mum on", "to buy milk".
    for _ in range(3):
        text = re.sub(r"^(?:to|about|that|and|then|on|at|by|for|due)\s+", "", text, flags=re.I)
        text = re.sub(r"\s+(?:on|at|by|due|from|in|for|every|and|the|to)$", "", text, flags=re.I)
        text = text.strip(" ,;:-–")
    return text[:1].upper() + text[1:] if text else text
