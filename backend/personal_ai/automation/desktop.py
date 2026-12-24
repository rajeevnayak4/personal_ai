"""Controlling apps on the Mac: scripted actions (Notes, Calendar, Mail drafts, Safari,
Music) and screen control through macOS Accessibility (read a window, click,
type, press keys, choose menus).

Safety rules, enforced in ``assess_app`` for every action:

* Some apps can never be controlled: this app itself (so the agent can't press
  its own Approve button), terminals and script editors (they would get around
  the sandbox), password managers and Keychain.
* Some apps always ask and can't be trusted permanently: System Settings, app
  installers, and code editors (they have built-in terminals).
* Any click, menu item, key or scripted action that sends, deletes, buys, pays,
  installs or signs out always asks, even in a trusted app.
* Otherwise the first action in an app asks once; the user can choose
  "Always allow" for that app (stored in ``app_trust``).
* Typing into a password field is refused. Keystrokes are only sent after
  checking the intended app is really in front.

Accessibility permission is granted by the user in System Settings; without it
the screen-control actions fail with instructions (nothing is faked).
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from datetime import datetime

from ..core import clock
from ..permissions.policy import Assessment

NEVER_APPS = {"my personal ai", "electron", "terminal", "iterm", "iterm2", "warp", "alacritty", "kitty", "hyper",
              "ghostty", "wezterm", "script editor", "automator", "shortcuts", "keychain access", "passwords",
              "1password", "1password 7", "bitwarden", "lastpass", "dashlane", "keepassxc", "enpass",
              "activity monitor", "console", "disk utility", "installer", "migration assistant", "boot camp assistant",
              "screen sharing", "directory utility", "loginwindow", "securityagent", "coreservicesuiagent"}
ASK_APPS = {"system settings", "system preferences", "app store", "visual studio code", "code", "cursor",
            "antigravity", "windsurf", "zed", "xcode", "intellij idea", "pycharm", "webstorm", "android studio",
            "sublime text", "nova", "bbedit"}
CRITICAL = re.compile(r"\b(send|sent|reply all|forward|post|publish|share|delete|remove|erase|trash|empty|discard|"
                      r"buy|purchase|pay|payment|checkout|check out|order|subscribe|donate|transfer|withdraw|"
                      r"install|uninstall|update now|restart|shut down|log ?out|sign ?out|format|reset|"
                      r"allow|accept|agree|confirm|unlock|grant|authori[sz]e)\b", re.I)
KEY_CODES = {"return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
             "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
             "forwarddelete": 117, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96}
MODIFIERS = {"cmd": "command down", "command": "command down", "shift": "shift down", "option": "option down",
             "alt": "option down", "ctrl": "control down", "control": "control down"}
CRITICAL_KEYS = {("cmd", "delete"), ("cmd", "backspace"), ("cmd", "q"), ("cmd", "w"), ("cmd", "shift", "delete"),
                 ("cmd", "option", "esc"), ("cmd", "ctrl", "q")}


class DesktopError(Exception):
    pass


def _norm(app: str) -> str:
    return " ".join((app or "").replace(".app", "").split()).lower()


def valid_app_name(app: str) -> bool:
    return bool(re.fullmatch(r"[\w .&+'()-]{1,60}", app or ""))


def trusted(conn: sqlite3.Connection, app: str) -> bool:
    return conn.execute("SELECT 1 FROM app_trust WHERE app = ?", (_norm(app),)).fetchone() is not None


def trust(conn: sqlite3.Connection, app: str) -> None:
    conn.execute("INSERT OR IGNORE INTO app_trust (app, label) VALUES (?, ?)", (_norm(app), app.strip()[:60]))
    conn.commit()


def untrust(conn: sqlite3.Connection, app: str) -> None:
    conn.execute("DELETE FROM app_trust WHERE app = ?", (_norm(app),))
    conn.commit()


def list_trust(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT app, label, created_at FROM app_trust ORDER BY label")]


def assess_app(conn: sqlite3.Connection, settings, app: str, action: str, critical_text: str = "",
               capability: str = "control", always_ask: str | None = None) -> Assessment:
    """Risk of doing ``action`` in ``app``. ``critical_text`` is a label, menu or text to check for
    sending/deleting/paying words."""
    if not valid_app_name(app):
        return Assessment("blocked", capability, "Give the app's name, like “Notes” or “Safari”.")
    n = _norm(app)
    if n in NEVER_APPS or "password" in n or "keychain" in n:
        return Assessment("blocked", capability, f"“{app}” can't be controlled by the agent: it could get around the "
                                                 "safety checks or holds passwords.")
    level = getattr(settings, "perm_control", "trust")
    if level == "off":
        return Assessment("blocked", capability, "App control is turned off in Settings → Permissions.")
    m = CRITICAL.search(critical_text or "")
    if m:
        return Assessment("dangerous", capability, f"{action} — “{m.group(0)}” could send, delete, buy, install or "
                                                   "change something important, so it always needs your OK.")
    if always_ask:
        return Assessment("sensitive", capability, always_ask)
    if n in ASK_APPS:
        why = "has a built-in terminal" if n not in ("system settings", "system preferences", "app store") else \
            "changes system settings or installs software"
        return Assessment("sensitive", capability, f"{action}. “{app}” {why}, so every action needs your OK.")
    if level == "trust" and trusted(conn, app):
        return Assessment("routine", capability, f"{action}. You've allowed the agent to use “{app}”.")
    return Assessment("sensitive", capability, f"{action}. The agent hasn't used “{app}” before.", trust_app=app)


# ---- running scripts ------------------------------------------------------------------
def _osa(script: str, args: list[str], lang: str = "AppleScript", timeout: float = 30) -> str:
    try:
        r = subprocess.run(["/usr/bin/osascript", "-l", lang, "-e", script, *args], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DesktopError("The app didn't respond in time") from exc
    if r.returncode != 0:
        err = r.stderr.strip()
        if "-1743" in err or "Not authorized to send Apple events" in err:
            raise DesktopError("macOS hasn't allowed this app to control that app. When macOS asks, click OK, or turn it "
                               "on in System Settings → Privacy & Security → Automation.")
        if "-25211" in err or "assistive access" in err.lower() or "not allowed assistive" in err.lower():
            raise DesktopError(ACCESSIBILITY_HELP)
        raise DesktopError(err.split("execution error:")[-1].strip()[:300] or "The script failed")
    return r.stdout.strip()


ACCESSIBILITY_HELP = ("Screen control needs Accessibility permission: open System Settings → Privacy & Security → "
                      "Accessibility and turn on My Personal AI (when running from source: the app you started it from, "
                      "e.g. Terminal or your code editor). Then try again.")


def accessibility_enabled() -> bool:
    try:
        return _osa('tell application "System Events" to get UI elements enabled', [], timeout=10) == "true"
    except DesktopError:
        return False


def running_apps() -> list[dict]:
    out = _osa("""function run() {
      const se = Application("System Events");
      const ps = se.applicationProcesses.whose({backgroundOnly: false});
      const names = ps.name(), front = ps.frontmost();
      return JSON.stringify(names.map((n, i) => ({name: n, frontmost: front[i]})));
    }""", [], "JavaScript")
    return json.loads(out or "[]")


def activate(app: str) -> None:
    _osa('on run argv\ntell application (item 1 of argv) to activate\nend run', [app])


def frontmost() -> str:
    return _osa('tell application "System Events" to get name of first application process whose frontmost is true', [])


READ_JS = r"""function run(argv) {
  const appName = argv[0], maxN = parseInt(argv[1]), maxD = parseInt(argv[2]);
  const se = Application("System Events");
  const procs = se.processes.whose({name: appName});
  if (procs.length === 0) return JSON.stringify({error: "not running"});
  const p = procs[0];
  const out = [];
  const keep = ["AXButton","AXTextField","AXTextArea","AXCheckBox","AXMenuButton","AXPopUpButton","AXLink",
                "AXRadioButton","AXSecureTextField","AXComboBox","AXSearchField","AXTab","AXCell","AXRow","AXMenuItem"];
  function prop(e, f) { try { const v = e[f](); return (v === null || v === undefined) ? "" : v; } catch (x) { return ""; } }
  function walk(e, path, depth) {
    if (out.length >= maxN || depth > maxD) return;
    const role = String(prop(e, "role"));
    let label = String(prop(e, "name") || prop(e, "description") || prop(e, "title") || "");
    let value = "";
    if (role !== "AXSecureTextField") { const v = prop(e, "value"); if (typeof v !== "object") value = String(v).slice(0, 200); }
    if (label || value || keep.indexOf(role) >= 0) {
      out.push({path: path, role: role, label: label.slice(0, 120), value: value, enabled: prop(e, "enabled") !== false,
                focused: prop(e, "focused") === true});
    }
    let kids = [];
    try { kids = e.uiElements(); } catch (x) {}
    for (let i = 0; i < kids.length && out.length < maxN; i++) walk(kids[i], path.concat([i]), depth + 1);
  }
  const wins = p.windows();
  const titles = [];
  for (let w = 0; w < wins.length && w < 2; w++) { titles.push(String(prop(wins[w], "name"))); walk(wins[w], [w], 0); }
  return JSON.stringify({app: appName, frontmost: p.frontmost(), windows: titles, elements: out});
}"""

ELEMENT_JS = r"""function el(appName, path) {
  const se = Application("System Events");
  const p = se.processes.whose({name: appName})[0];
  let e = p.windows[path[0]];
  for (let i = 1; i < path.length; i++) e = e.uiElements[path[i]];
  return e;
}
"""

CLICK_JS = ELEMENT_JS + r"""function run(argv) {
  const e = el(argv[0], JSON.parse(argv[1]));
  if (String(e.role()) === "AXSecureTextField") throw new Error("password field");
  try { e.actions.byName("AXPress").perform(); } catch (x) { Application("System Events").click(e); }
  return "ok";
}"""

FOCUS_TYPE_JS = ELEMENT_JS + r"""function run(argv) {
  const appName = argv[0], path = JSON.parse(argv[1]), text = argv[2];
  const se = Application("System Events");
  if (path.length) {
    const e = el(appName, path);
    if (String(e.role()) === "AXSecureTextField") throw new Error("password field");
    try { e.focused = true; } catch (x) {}
  }
  const front = se.processes.whose({frontmost: true})[0].name();
  if (front !== appName) throw new Error("wrong app in front: " + front);
  try {
    const f = se.processes.whose({name: appName})[0].attributes.byName("AXFocusedUIElement").value();
    if (f && String(f.role()) === "AXSecureTextField") throw new Error("password field");
  } catch (x) { if (String(x).indexOf("password field") >= 0) throw x; }
  se.keystroke(text);
  return "ok";
}"""


def read_window(app: str, max_elements: int = 120, depth: int = 9) -> dict:
    data = json.loads(_osa(READ_JS, [app, str(max_elements), str(depth)], "JavaScript", timeout=60) or "{}")
    if data.get("error") == "not running":
        raise DesktopError(f"“{app}” isn't open. Use open_app first.")
    for i, e in enumerate(data.get("elements", []), 1):
        e["n"] = i
    return data


def describe_window(data: dict) -> str:
    lines = [f"{data['app']} — windows: {', '.join(t or '(untitled)' for t in data.get('windows', [])) or 'none'}"]
    for e in data.get("elements", []):
        role = e["role"].replace("AX", "")
        bits = [f"[{e['n']}] {role}"]
        if e["label"]:
            bits.append(f"“{e['label']}”")
        if e["value"] and e["value"] != e["label"]:
            bits.append(f"value: {e['value'][:80]}")
        if not e["enabled"]:
            bits.append("(disabled)")
        if e["focused"]:
            bits.append("(focused)")
        if role == "SecureTextField":
            bits.append("(password field: the agent can't type here)")
        lines.append(" ".join(bits))
    return "\n".join(lines)


def click(app: str, path: list[int]) -> None:
    try:
        activate(app)
        _osa(CLICK_JS, [app, json.dumps(path)], "JavaScript")
    except DesktopError as exc:
        if "password field" in str(exc):
            raise DesktopError("That's a password field; the agent never handles passwords.") from exc
        raise


def type_text(app: str, text: str, path: list[int] | None = None) -> None:
    activate(app)
    try:
        _osa(FOCUS_TYPE_JS, [app, json.dumps(path or []), text], "JavaScript", timeout=60)
    except DesktopError as exc:
        msg = str(exc)
        if "password field" in msg:
            raise DesktopError("That's a password field; the agent never types passwords.") from exc
        if "wrong app in front" in msg:
            raise DesktopError(f"Stopped: another app ({msg.split(':')[-1].strip()}) came to the front, so nothing was typed.") from exc
        raise


def parse_keys(combo: str) -> tuple[list[str], str]:
    parts = [p.strip().lower() for p in re.split(r"[+\-]", combo) if p.strip()]
    if not parts:
        raise DesktopError("No key given")
    mods, key = parts[:-1], parts[-1]
    for m in mods:
        if m not in MODIFIERS:
            raise DesktopError(f"Unknown modifier “{m}” (use cmd, shift, option, ctrl)")
    if key not in KEY_CODES and len(key) != 1:
        raise DesktopError(f"Unknown key “{key}”")
    return mods, key


def is_critical_key(combo: str) -> bool:
    try:
        mods, key = parse_keys(combo)
    except DesktopError:
        return False
    norm = tuple(sorted({"command" if m in ("cmd", "command") else "option" if m == "alt" else "ctrl" if m == "control"
                         else m for m in mods})) + (key,)
    crit = {tuple(sorted({"command" if x == "cmd" else x for x in k[:-1]})) + (k[-1],) for k in CRITICAL_KEYS}
    return norm in crit


def press(app: str, combo: str) -> None:
    mods, key = parse_keys(combo)
    activate(app)
    if frontmost() != app:
        raise DesktopError("Stopped: the app isn't in front, so no key was pressed.")
    using = "{" + ", ".join(MODIFIERS[m] for m in mods) + "}" if mods else "{}"
    if key in KEY_CODES:
        _osa(f'tell application "System Events" to key code {KEY_CODES[key]} using {using}', [])
    else:
        _osa(f'on run argv\ntell application "System Events" to keystroke (item 1 of argv) using {using}\nend run', [key])


MENU_JS = r"""function run(argv) {
  const appName = argv[0], path = JSON.parse(argv[1]);
  const se = Application("System Events");
  const p = se.processes.whose({name: appName})[0];
  let item = p.menuBars[0].menuBarItems.byName(path[0]);
  let menu = item.menus[0];
  for (let i = 1; i < path.length; i++) {
    item = menu.menuItems.byName(path[i]);
    if (i < path.length - 1) menu = item.menus[0];
  }
  item.click();
  return "ok";
}"""


def menu(app: str, path: list[str]) -> None:
    activate(app)
    _osa(MENU_JS, [app, json.dumps(path)], "JavaScript")


# ---- scripted app actions --------------------------------------------------------------
def _html(text: str) -> str:
    esc = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "<br>".join(esc.splitlines())


def notes_create(title: str, body: str) -> str:
    html = f"<h1>{_html(title)}</h1>{_html(body)}"
    return _osa('on run argv\ntell application "Notes"\nset n to make new note with properties {body:(item 1 of argv)}\n'
                'return id of n\nend tell\nend run', [html])


def _as_date(iso: str) -> datetime:
    return clock.parse_iso(iso) if "T" in iso else clock.parse_iso(iso + "T09:00:00")


DATE_AS = """on mk(y, mo, d, h, mi)
  set dt to current date
  set day of dt to 1
  set year of dt to y
  set month of dt to mo
  set day of dt to d
  set hours of dt to h
  set minutes of dt to mi
  set seconds of dt to 0
  return dt
end mk
"""


def calendar_add(title: str, start: str, end: str | None, calendar: str | None, notes: str | None) -> str:
    s = _as_date(start)
    e = _as_date(end) if end else s.replace(hour=min(s.hour + 1, 23))
    if e <= s:
        raise DesktopError("The end must be after the start")
    args = [title, notes or "", calendar or "", *[str(x) for x in (s.year, s.month, s.day, s.hour, s.minute,
                                                                    e.year, e.month, e.day, e.hour, e.minute)]]
    script = DATE_AS + """on run argv
  set sd to mk((item 4 of argv) as integer, (item 5 of argv) as integer, (item 6 of argv) as integer, (item 7 of argv) as integer, (item 8 of argv) as integer)
  set ed to mk((item 9 of argv) as integer, (item 10 of argv) as integer, (item 11 of argv) as integer, (item 12 of argv) as integer, (item 13 of argv) as integer)
  tell application "Calendar"
    if (item 3 of argv) is "" then
      set c to first calendar whose writable is true
    else
      set c to calendar (item 3 of argv)
    end if
    set ev to make new event at end of events of c with properties {summary:(item 1 of argv), start date:sd, end date:ed, description:(item 2 of argv)}
    return (name of c) & "|" & (uid of ev)
  end tell
end run"""
    return _osa(script, args, timeout=60)


def calendar_events(days: int) -> list[dict]:
    script = """on run argv
  set n to (item 1 of argv) as integer
  set t0 to current date
  set time of t0 to 0
  set t1 to t0 + n * days
  set out to ""
  tell application "Calendar"
    repeat with c in calendars
      repeat with ev in (every event of c whose start date ≥ t0 and start date < t1)
        set out to out & (summary of ev) & "\t" & ((start date of ev) as «class isot» as string) & "\t" & (name of c) & linefeed
      end repeat
    end repeat
  end tell
  return out
end run"""
    out = _osa(script, [str(days)], timeout=90)
    events = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            events.append({"title": parts[0], "start": parts[1], "calendar": parts[2]})
    return sorted(events, key=lambda e: e["start"])


def mail_message(to: str, subject: str, body: str, send: bool) -> str:
    script = """on run argv
  tell application "Mail"
    set m to make new outgoing message with properties {subject:(item 2 of argv), content:(item 3 of argv), visible:true}
    tell m to make new to recipient at end of to recipients with properties {address:(item 1 of argv)}
    if (item 4 of argv) is "send" then
      send m
      return "sent"
    end if
    activate
    return "draft"
  end tell
end run"""
    return _osa(script, [to, subject, body, "send" if send else "draft"], timeout=60)


def safari_open(url: str) -> None:
    r = subprocess.run(["/usr/bin/open", "-a", "Safari", url], capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise DesktopError(r.stderr.strip() or "Safari couldn't open it")


def music(action: str) -> str:
    cmd = {"play": "play", "pause": "pause", "next": "next track", "previous": "previous track",
           "playpause": "playpause"}.get(action)
    if not cmd:
        raise DesktopError("Use play, pause, next, previous or playpause")
    return _osa(f'tell application "Music" to {cmd}', [])


def quit_app(app: str) -> None:
    _osa('on run argv\ntell application (item 1 of argv) to quit\nend run', [app])
