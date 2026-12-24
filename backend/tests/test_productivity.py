"""Phase 5: tasks, natural-language parsing, recurrence, reminders, projects, goals and planning."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from personal_ai.core import clock
from personal_ai.database import connect
from personal_ai.productivity import recurrence, reminders
from personal_ai.productivity.parser import parse
from tests.conftest import read_events

NZ = ZoneInfo("Pacific/Auckland")
NOW = datetime(2027, 3, 10, 14, 30, tzinfo=NZ)  # a Wednesday


@pytest.fixture(autouse=True)
def nz_time(monkeypatch):
    monkeypatch.setenv("PAI_TZ", "Pacific/Auckland")


def today() -> date:
    return clock.now().date()


def db(client):
    return connect(client.app.state.config.db_path)


# ---- parser -----------------------------------------------------------------------
@pytest.mark.parametrize("text, title, due, at, rule", [
    ("remind me tomorrow at 9 AM to call the dentist", "Call the dentist", "2027-03-11", "09:00", None),
    ("Submit timesheet every Friday at 4pm", "Submit timesheet", "2027-03-12", "16:00", "FREQ=WEEKLY;BYDAY=FR"),
    ("dinner with Sam at 7", "Dinner with Sam", "2027-03-10", "19:00", None),
    ("gym every monday, wednesday and friday at 6:30am", "Gym", "2027-03-12", "06:30",
     "FREQ=WEEKLY;BYDAY=MO,WE,FR"),
    ("pay the power bill on the 20th every month", "Pay the power bill", "2027-03-20", None,
     "FREQ=MONTHLY;BYMONTHDAY=20"),
    ("water plants every 2 weeks", "Water plants", None, None, "FREQ=WEEKLY;INTERVAL=2"),
    ("book flights in 3 days", "Book flights", "2027-03-13", None, None),
    ("renew passport 14 March", "Renew passport", "2027-03-14", None, None),
])
def test_parser_examples(text, title, due, at, rule):
    p = parse(text, NOW)
    assert p.title == title
    if due:
        assert p.due_date.isoformat() == due
    assert (p.due_time.strftime("%H:%M") if p.due_time else None) == at
    assert p.recurrence == rule


def test_parser_priority_project_estimate():
    p = parse("write report #work !high for 45 min", NOW)
    assert (p.title, p.priority, p.project, p.estimate_minutes) == ("Write report", "high", "work", 45)


def test_parser_guesses_are_flagged_not_silent():
    dinner = parse("dinner with Sam at 7", NOW)
    assert dinner.warnings  # assumed evening
    assert {"text": "at 7", "meaning": "7 pm"} in dinner.matched
    assert parse("remind me to call mum", NOW).warnings  # no time: no reminder set
    assert parse("remind me to call mum", NOW).reminder_at is None
    bad = parse("meeting at 25:00", NOW)
    assert bad.due_time is None and bad.warnings and "25:00" in bad.title


def test_parser_reminder_without_time_uses_default():
    p = parse("remind me tomorrow to pay rent", NOW, default_reminder_time=time(8, 30))
    assert p.reminder_at == datetime(2027, 3, 11, 8, 30, tzinfo=NZ)
    assert p.warnings


def test_parser_day_month_order():
    assert parse("dentist 5/4", NOW, day_first=True).due_date == date(2027, 4, 5)
    assert parse("dentist 5/4", NOW, day_first=False).due_date == date(2027, 5, 4)
    assert parse("dentist 3/4", NOW, day_first=False).due_date == date(2028, 3, 4)  # 4 March has passed


# ---- recurrence ------------------------------------------------------------------
def test_recurrence_across_daylight_saving():
    # NZ daylight saving ends on Sunday 4 April 2027: 9 am stays 9 am local.
    nxt = recurrence.following("FREQ=WEEKLY;BYDAY=FR", date(2027, 4, 2), time(9), datetime(2027, 4, 2, 9, 30, tzinfo=NZ))
    assert nxt == date(2027, 4, 9)
    assert clock.to_utc_iso(datetime(2027, 4, 2, 9, tzinfo=NZ)) == "2027-04-01T20:00:00.000Z"
    assert clock.to_utc_iso(datetime(2027, 4, 9, 9, tzinfo=NZ)) == "2027-04-08T21:00:00.000Z"


def test_overdue_daily_task_moves_to_upcoming_day():
    nxt = recurrence.following("FREQ=DAILY", date(2027, 3, 1), time(8), NOW)
    assert nxt == date(2027, 3, 11)  # 8 am today has passed


def test_rejects_unsupported_rules():
    assert not recurrence.valid("FREQ=SECONDLY")
    assert not recurrence.valid("FREQ=DAILY;UNTIL=20270101;X-EVIL=1")
    assert recurrence.describe("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO") == "every 2 weeks on Monday"


# ---- tasks API -----------------------------------------------------------------------
def make(client, **fields):
    r = client.post("/api/tasks", json=fields)
    assert r.status_code == 201, r.text
    return r.json()


def test_parse_then_create_saves_exactly_the_preview(client):
    r = client.post("/api/tasks/parse", json={"text": "remind me tomorrow at 9 AM to call the dentist #health"})
    assert r.status_code == 200
    preview = r.json()
    assert preview["intent"] == "reminder" and preview["project"] == {"id": None, "name": "Health", "new": True}
    assert client.get("/api/tasks").json() == []  # nothing saved yet
    task = make(client, **preview["task"], reminders=preview["reminders"], new_project="Health", source="typed")
    assert task["title"] == "Call the dentist" and task["due_time"] == "09:00"
    assert task["due_date"] == (today() + timedelta(days=1)).isoformat()
    assert task["project_name"] == "Health" and len(task["reminders"]) == 1
    # the #health project now exists and is reused
    again = client.post("/api/tasks/parse", json={"text": "floss #health"}).json()
    assert again["project"]["new"] is False


def test_task_validation(client):
    assert client.post("/api/tasks", json={"title": "x", "due_time": "09:00"}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "recurrence": "FREQ=DAILY"}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "due_date": "2027-02-31"}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "project_id": 999}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "priority": "urgent"}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "remind_at_due": True}).status_code == 422


def test_views_and_overdue(client):
    t = today()
    make(client, title="Late", due_date=(t - timedelta(days=2)).isoformat())
    make(client, title="Now", due_date=t.isoformat())
    make(client, title="Later", due_date=(t + timedelta(days=3)).isoformat())
    make(client, title="Whenever")
    titles = lambda view: [x["title"] for x in client.get(f"/api/tasks?view={view}").json()]  # noqa: E731
    assert set(titles("today")) == {"Late", "Now"}
    assert titles("upcoming") == ["Later"]
    assert titles("someday") == ["Whenever"]
    late = next(x for x in client.get("/api/tasks?view=today").json() if x["title"] == "Late")
    assert late["overdue"] is True
    summary = client.get("/api/tasks/summary").json()
    assert summary["overdue"] == 1 and summary["today"] == 1
    assert summary["next_up"][0]["title"] == "Late"  # overdue first
    assert [x["title"] for x in client.get("/api/tasks?view=all&q=whenev").json()] == ["Whenever"]


def test_changing_due_time_moves_reminders(client):
    d = (today() + timedelta(days=2)).isoformat()
    task = make(client, title="Call", due_date=d, due_time="10:00", remind_at_due=True)
    before = clock.parse_iso(task["reminders"][0]["remind_at"])
    moved = client.patch(f"/api/tasks/{task['id']}", json={"due_time": "11:30"}).json()
    assert moved["due_date"] == d  # date kept
    assert clock.parse_iso(moved["reminders"][0]["remind_at"]) - before == timedelta(minutes=90)


def test_completing_repeating_task_creates_next_with_reminder_offset(client):
    d = today() + timedelta(days=1)
    due = datetime.combine(d, time(16), tzinfo=NZ)
    task = make(client, title="Timesheet", due_date=d.isoformat(), due_time="16:00", recurrence="FREQ=DAILY",
                reminders=[clock.to_utc_iso(due - timedelta(minutes=30))])
    r = client.post(f"/api/tasks/{task['id']}/complete").json()
    assert r["task"]["status"] == "done" and r["task"]["completed_at"]
    nxt = r["next"]
    assert nxt["due_date"] == (d + timedelta(days=1)).isoformat() and nxt["due_time"] == "16:00"
    assert nxt["recurrence"] == "FREQ=DAILY"
    rem = clock.parse_iso(nxt["reminders"][0]["remind_at"])
    assert rem == datetime.combine(d + timedelta(days=1), time(15, 30), tzinfo=NZ)
    # the finished task's reminder will not fire
    assert client.get(f"/api/tasks/{task['id']}").json()["reminders"][0]["delivered"]
    # completing again does nothing more
    assert client.post(f"/api/tasks/{task['id']}/complete").json()["next"] is None
    reopened = client.post(f"/api/tasks/{task['id']}/reopen").json()
    assert reopened["status"] == "todo" and reopened["completed_at"] is None


def test_delete_task(client):
    task = make(client, title="Gone")
    assert client.delete(f"/api/tasks/{task['id']}").status_code == 204
    assert client.get(f"/api/tasks/{task['id']}").status_code == 404


# ---- reminders & notifications ------------------------------------------------------
def test_reminder_fires_once_as_notification(client):
    soon = clock.now() + timedelta(seconds=1)
    task = make(client, title="Stretch", due_date=today().isoformat(), reminders=[clock.to_utc_iso(soon)])
    conn = db(client)
    assert reminders.fire_due(conn, clock.now()) == []  # not yet
    fired = reminders.fire_due(conn, soon + timedelta(seconds=5))
    assert len(fired) == 1 and fired[0]["title"] == "Stretch"
    assert reminders.fire_due(conn, soon + timedelta(minutes=1)) == []  # only once
    conn.close()
    pending = client.get("/api/notifications/pending").json()
    assert pending["enabled"] and [n["title"] for n in pending["notifications"]] == ["Stretch"]
    client.post("/api/notifications/shown", json={"ids": [n["id"] for n in pending["notifications"]]})
    assert client.get("/api/notifications/pending").json()["notifications"] == []
    attention = client.get("/api/reminders").json()["attention"]
    assert [a["task_id"] for a in attention] == [task["id"]]


def test_missed_reminder_says_so(client):
    past = clock.now() - timedelta(hours=3)
    make(client, title="Missed one", due_date=today().isoformat(), reminders=[clock.to_utc_iso(past)])
    n = client.get("/api/notifications/pending").json()["notifications"]
    assert n and n[0]["body"].startswith("Missed reminder")


def test_reminder_for_finished_task_is_dropped(client):
    soon = clock.now() + timedelta(minutes=5)
    task = make(client, title="Done early", reminders=[clock.to_utc_iso(soon)])
    client.patch(f"/api/tasks/{task['id']}", json={"status": "cancelled"})
    conn = db(client)
    assert reminders.fire_due(conn, soon + timedelta(minutes=1)) == []
    conn.close()


def test_snooze_and_dismiss(client):
    past = clock.now() - timedelta(minutes=1)
    task = make(client, title="Snoozy", reminders=[clock.to_utc_iso(past)])
    client.get("/api/notifications/pending")
    rid = task["reminders"][0]["id"]
    r = client.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10})
    assert r.status_code == 200 and r.json()["delivered"] == 0
    assert clock.parse_iso(r.json()["remind_at"]) > clock.now() + timedelta(minutes=9)
    assert client.get("/api/reminders").json()["attention"] == []
    assert client.post(f"/api/reminders/{rid}/snooze", json={}).status_code == 422
    assert client.post(f"/api/reminders/{rid}/dismiss").status_code == 204
    assert client.post("/api/reminders/999/dismiss").status_code == 404
    assert client.delete(f"/api/reminders/{rid}").status_code == 204


def test_notifications_disabled_are_not_popped(client):
    client.patch("/api/settings", json={"notifications_enabled": False}).raise_for_status()
    make(client, title="Quiet", reminders=[clock.to_utc_iso(clock.now() - timedelta(minutes=1))])
    r = client.get("/api/notifications/pending").json()
    assert r == {"enabled": False, "notifications": []}
    assert len(client.get("/api/reminders").json()["attention"]) == 1  # still shown inside the app


def test_scheduler_check(client):
    make(client, title="Tick", reminders=[clock.to_utc_iso(clock.now() - timedelta(seconds=30))])
    assert [n["title"] for n in client.app.state.reminders.check()] == ["Tick"]


# ---- projects & goals -----------------------------------------------------------------
def test_project_progress_and_delete_keeps_tasks(client):
    p = client.post("/api/projects", json={"name": "House move", "priority": "high",
                                           "target_date": "2027-06-01"}).json()
    assert client.post("/api/projects", json={"name": "house move"}).status_code == 422  # duplicate
    a = make(client, title="Book truck", project_id=p["id"])
    make(client, title="Pack books", project_id=p["id"], due_date=(today() - timedelta(days=1)).isoformat())
    cancelled = make(client, title="Never mind", project_id=p["id"], due_date=today().isoformat())
    client.patch(f"/api/tasks/{cancelled['id']}", json={"status": "cancelled"})
    client.post(f"/api/tasks/{a['id']}/complete")
    detail = client.get(f"/api/projects/{p['id']}").json()
    assert detail["progress"] | {"next_due": None} == {"total": 2, "done": 1, "open": 1, "overdue": 1,
                                                        "next_due": None, "percent": 50}
    assert len(detail["tasks"]) == 3
    listed = client.get("/api/projects").json()
    assert listed[0]["name"] == "House move" and listed[0]["progress"]["percent"] == 50
    client.patch(f"/api/projects/{p['id']}", json={"status": "archived"})
    assert client.get("/api/projects").json() == []
    assert client.delete(f"/api/projects/{p['id']}").json() == {"deleted_tasks": 0}
    assert all(t["project_id"] is None for t in client.get("/api/tasks?view=all").json())


def test_goals_tasks_and_numeric(client):
    g = client.post("/api/goals", json={"title": "Get fit"}).json()
    t1 = make(client, title="Run 5k", goal_id=g["id"])
    make(client, title="Swim", goal_id=g["id"])
    client.post(f"/api/tasks/{t1['id']}/complete")
    g = client.get(f"/api/goals/{g['id']}").json()
    assert g["progress"]["percent"] == 50 and g["reached"] is False and len(g["tasks"]) == 2

    assert client.post("/api/goals", json={"title": "Save", "kind": "numeric"}).status_code == 422
    s = client.post("/api/goals", json={"title": "Save", "kind": "numeric", "target_value": 1000, "unit": "$"}).json()
    assert client.post(f"/api/goals/{s['id']}/progress", json={"add": 250, "note": "pay day"}).json()["progress"]["percent"] == 25
    r = client.post(f"/api/goals/{s['id']}/progress", json={"value": 1000}).json()
    assert r["reached"] is True and r["status"] == "active"  # the user decides when it's achieved
    assert [h["value"] for h in r["history"]] == [250, 1000]
    assert client.post(f"/api/goals/{s['id']}/progress", json={"add": -5000}).status_code == 422
    assert client.post(f"/api/goals/{g['id']}/progress", json={"add": 1}).status_code == 422  # tasks goal
    assert client.patch(f"/api/goals/{s['id']}", json={"status": "achieved"}).json()["status"] == "achieved"
    assert client.delete(f"/api/goals/{s['id']}").status_code == 204


# ---- planning ------------------------------------------------------------------------
def test_planning_agenda_ranges(client):
    t = today()
    make(client, title="Late", due_date=(t - timedelta(days=1)).isoformat())
    make(client, title="Today", due_date=t.isoformat(), estimate_minutes=30)
    make(client, title="Important someday", priority="high")
    day = client.get("/api/planning?period=day").json()
    assert day["start"] == day["end"] == t.isoformat()
    assert [x["title"] for x in day["days"][0]["tasks"]] == ["Today"]
    assert [x["title"] for x in day["overdue"]] == ["Late"]
    week = client.get(f"/api/planning?period=week&date={t.isoformat()}").json()
    listed = [x["title"] for d in week["days"] for x in d["tasks"]]
    assert not set(x["title"] for x in week["overdue"]) & set(listed)  # never listed twice
    assert [x["title"] for x in day["unscheduled"]] == ["Important someday"]
    assert day["stats"]["estimated_minutes"] == 30
    week = client.get("/api/planning?period=week&date=2027-03-10").json()
    assert (week["start"], week["end"], len(week["days"])) == ("2027-03-08", "2027-03-14", 7)
    month = client.get("/api/planning?period=month&date=2027-02-10").json()
    assert (month["start"], month["end"]) == ("2027-02-01", "2027-02-28")
    assert client.get("/api/planning?period=day&date=nope").status_code == 422


def test_written_plan_is_saved_and_editable(client, provider):
    make(client, title="Dentist", due_date=today().isoformat(), due_time="10:00")
    provider.reply = "**Overview:** one fixed appointment. 10:00 Dentist."
    r = client.post("/api/planning/write", json={"period": "day", "date": today().isoformat(), "focus": "keep it light"})
    events = read_events(r)
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    prompt = provider.calls[-1][1]
    assert "Never invent tasks" in prompt[0].content and "Dentist" in prompt[1].content
    assert "keep it light" in prompt[1].content
    plan = client.get("/api/planning?period=day").json()["plan"]
    assert plan["content"].startswith("**Overview:**")
    edited = client.patch(f"/api/planning?period=day&date={today().isoformat()}", json={"content": "My own plan"})
    assert edited.json()["content"] == "My own plan" and edited.json()["focus"] == "keep it light"


# ---- chat ---------------------------------------------------------------------------
def test_chat_offers_task_but_never_creates_it(client, provider):
    cid = client.post("/api/conversations", json={}).json()["id"]
    r = client.post(f"/api/conversations/{cid}/messages", json={"content": "Remind me tomorrow at 9 AM to call the bank"})
    events = read_events(r)
    done = next(e for e in events if e["type"] == "done")
    system = provider.calls[-1][1][0].content if not provider.calls[-1][2].max_tokens == 24 else provider.calls[-2][1][0].content
    assert "Never say it has already been set" in system
    assert client.get("/api/tasks?view=all").json() == []  # offered only
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    assistant = msgs[-1]
    suggestion = assistant["metadata"]["suggested_task"]
    assert suggestion["state"] == "offered" and suggestion["task"]["title"] == "Call the bank"
    assert done
    task = make(client, **suggestion["task"], reminders=suggestion["reminders"], source="chat")
    r = client.post(f"/api/conversations/{cid}/messages/{assistant['id']}/suggestion",
                    json={"state": "created", "task_id": task["id"]})
    assert r.json()["suggested_task"]["state"] == "created"
    user_msg = msgs[-2]
    assert client.post(f"/api/conversations/{cid}/messages/{user_msg['id']}/suggestion",
                       json={"state": "dismissed"}).status_code == 409


def test_chat_sees_agenda_only_when_asked(client, provider):
    make(client, title="Pick up parcel", due_date=today().isoformat())
    cid = client.post("/api/conversations", json={}).json()["id"]

    def system_for(text):
        client.post(f"/api/conversations/{cid}/messages", json={"content": text})
        main = [c for c in provider.calls if c[2].max_tokens != 24 and c[2].format is None][-1]
        return main[1][0].content

    assert "Pick up parcel" in system_for("What do I have on today?")
    assert "Pick up parcel" not in system_for("Tell me a fun fact about otters")
