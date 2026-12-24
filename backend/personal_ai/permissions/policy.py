"""Where the agent may work, and how risky each action is.

Every agent action is classified before it runs:

* ``routine``: inside an approved folder and reversible: runs without asking
  (unless the user's permission level for that capability is "ask").
* ``sensitive``: outside approved folders, overwriting, moving to the Trash,
  opening apps, reading sensitive memories: waits for approval.
* ``dangerous``: arbitrary commands and anything that could cause damage: waits
  for approval, shown in red.
* ``blocked``: never allowed (the app's own data and secrets, system folders,
  admin commands), or switched off in Settings. No approval can unlock these.

Paths are resolved (``~``, ``..`` and symlinks) before any check, so a link or a
relative path can't be used to step outside a folder.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from ..core.settings import AppSettings

CAPABILITIES = ("read", "write", "execute", "transmit", "control", "none")
ORDER = {"routine": 0, "sensitive": 1, "dangerous": 2, "blocked": 3}
HOME = Path.home()

# Never readable or writable by the agent, whatever is approved.
_SECRET_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".ollama", ".config/gh",
                "Library/Keychains", "Library/Cookies", "Library/Mail", "Library/Messages",
                "Library/Safari", "Library/Application Support/Google/Chrome",
                "Library/Application Support/Firefox", "Library/Containers", "Library/Group Containers")
_SECRET_NAMES = (".env", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "id_rsa", "id_ed25519")
_SYSTEM = ("/System", "/bin", "/sbin", "/usr", "/etc", "/private", "/Library", "/Applications", "/opt", "/var",
           "/dev", "/cores", "/Volumes")


class PolicyError(ValueError):
    pass


@dataclass
class Assessment:
    risk: str          # routine | sensitive | dangerous | blocked
    capability: str    # read | write | execute | transmit | control | none
    reason: str
    trust_app: str | None = None   # approving may also trust this app from now on

    def worse(self, other: "Assessment") -> "Assessment":
        return other if ORDER[other.risk] > ORDER[self.risk] else self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Root:
    id: int
    path: Path
    label: str | None
    access: str        # read | readwrite
    builtin: bool


def _real(p: Path) -> Path:
    return Path(os.path.realpath(p))


class Policy:
    def __init__(self, conn: sqlite3.Connection, settings: AppSettings, data_dir: Path, workspace: Path,
                 protected: tuple[Path, ...] = (), app_code: tuple[Path, ...] = ()):
        self.settings = settings
        self.workspace = _real(workspace)
        self.roots = [Root(r["id"], _real(Path(r["path"])), r["label"], r["access"], bool(r["builtin"]))
                      for r in conn.execute("SELECT * FROM workspace_roots ORDER BY length(path) DESC")]
        self.protected = tuple(_real(p) for p in (data_dir, *protected))   # never read or written
        self.app_code = tuple(_real(p) for p in app_code)                  # readable, never written

    # ---- paths --------------------------------------------------------------
    def resolve(self, value: str | os.PathLike, base: Path | None = None) -> Path:
        """Absolute, real path. Relative paths are taken from the workspace folder."""
        text = os.fspath(value)
        if not text.strip() or "\x00" in text:
            raise PolicyError("Empty or invalid path")
        p = Path(text.strip()).expanduser()
        if not p.is_absolute():
            p = (base or self.workspace) / p
        return _real(p)

    def root_of(self, path: Path) -> Root | None:
        for r in self.roots:  # longest first
            if path == r.path or path.is_relative_to(r.path):
                return r
        return None

    def blocked_reason(self, path: Path) -> str | None:
        for p in self.protected:
            if path == p or path.is_relative_to(p):
                return "This is the app's own data or code, which the agent may never touch."
        for d in _SECRET_DIRS:
            s = _real(HOME / d)
            if path == s or path.is_relative_to(s):
                return f"~/{d} holds passwords, keys or private app data."
        if path.name in _SECRET_NAMES:
            return f"“{path.name}” files usually hold passwords or keys."
        if not path.is_relative_to(_real(HOME)) and not self.root_of(path):
            for s in _SYSTEM:
                if path == Path(s) or path.is_relative_to(_real(Path(s))) or path.is_relative_to(Path(s)):
                    return "System folders are off-limits."
        return None

    # ---- assessments ----------------------------------------------------------
    def read(self, path: Path) -> Assessment:
        why = self.blocked_reason(path)
        if why:
            return Assessment("blocked", "read", why)
        root = self.root_of(path)
        if root:
            return Assessment("routine", "read", f"Reading inside the approved folder “{root.label or root.path.name}”.")
        return Assessment("sensitive", "read", "This is outside your approved folders.")

    def write(self, path: Path, *, overwrite: bool = False, removing: bool = False) -> Assessment:
        why = self.blocked_reason(path)
        if why:
            return Assessment("blocked", "write", why)
        if any(path == c or path.is_relative_to(c) for c in self.app_code):
            return Assessment("blocked", "write", "This is My Personal AI's own code, which the agent may read but never change.")
        root = self.root_of(path)
        if not path.is_relative_to(_real(HOME)) and not root:
            return Assessment("blocked", "write", "The agent only changes files inside your home folder.")
        if root and path == root.path and (overwrite or removing):
            return Assessment("blocked", "write", "An approved folder itself can't be replaced or removed.")
        if removing:
            return Assessment("sensitive", "write", "Moving something to the Trash needs your approval.")
        if overwrite:
            return Assessment("sensitive", "write", "This replaces a file that already exists.")
        if root and root.access == "readwrite":
            return Assessment("routine", "write", f"Inside the approved folder “{root.label or root.path.name}”.")
        if root:
            return Assessment("sensitive", "write", f"“{root.label or root.path.name}” is approved for reading only.")
        return Assessment("sensitive", "write", "This is outside your approved folders.")

    def apply_settings(self, a: Assessment) -> Assessment:
        """The user's permission levels can make an action stricter, never looser."""
        if a.risk == "blocked" or a.capability == "none":
            return a
        level = getattr(self.settings, f"perm_{a.capability}")
        if level == "ask" and a.trust_app:
            a = Assessment(a.risk, a.capability, a.reason)  # every action asks: nothing is trusted permanently
        if level == "off":
            return Assessment("blocked", a.capability,
                              f"{a.capability.capitalize()} actions are turned off in Settings → Permissions.")
        if a.risk == "routine" and level == "ask":
            return Assessment("sensitive", a.capability,
                              f"Settings ask for approval for every {a.capability} action.")
        return a

    def readable_roots(self) -> list[Path]:
        return [r.path for r in self.roots]

    def writable_roots(self) -> list[Path]:
        return [r.path for r in self.roots if r.access == "readwrite"]


# ---- approved folders --------------------------------------------------------------
def list_roots(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM workspace_roots ORDER BY builtin DESC, path"):
        d = dict(r)
        d["builtin"] = bool(d["builtin"])
        d["exists"] = Path(d["path"]).is_dir()
        out.append(d)
    return out


def add_root(conn: sqlite3.Connection, policy: Policy, path: str, access: str, label: str | None = None) -> dict:
    if access not in ("read", "readwrite"):
        raise PolicyError("Access is read or readwrite")
    p = policy.resolve(path)
    if not p.is_dir():
        raise PolicyError("That folder doesn't exist")
    home = _real(HOME)
    if p == home or not p.is_relative_to(home):
        raise PolicyError("Choose a specific folder inside your home folder, not your whole home folder or the system.")
    why = policy.blocked_reason(p)
    if why:
        raise PolicyError(why)
    for prot in (*policy.protected, *policy.app_code):
        if (prot == p or prot.is_relative_to(p) or p.is_relative_to(prot)) and access == "readwrite":
            raise PolicyError("This folder contains the app's own data or code, so it can only be added as read-only.")
    if conn.execute("SELECT 1 FROM workspace_roots WHERE path = ?", (str(p),)).fetchone():
        raise PolicyError("That folder is already approved")
    cur = conn.execute("INSERT INTO workspace_roots (path, label, access) VALUES (?, ?, ?)",
                       (str(p), (label or p.name)[:80], access))
    conn.commit()
    return next(r for r in list_roots(conn) if r["id"] == cur.lastrowid)


def update_root(conn: sqlite3.Connection, root_id: int, access: str | None = None, label: str | None = None,
                policy: Policy | None = None) -> dict:
    row = conn.execute("SELECT * FROM workspace_roots WHERE id = ?", (root_id,)).fetchone()
    if not row:
        raise KeyError(root_id)
    if access is not None:
        if access not in ("read", "readwrite"):
            raise PolicyError("Access is read or readwrite")
        if row["builtin"] and access != "readwrite":
            raise PolicyError("The agent's own workspace folder is always read and write.")
        if policy and access == "readwrite":
            p = Path(row["path"])
            if any(prot == p or prot.is_relative_to(p) or p.is_relative_to(prot) for prot in (*policy.protected, *policy.app_code)):
                raise PolicyError("This folder contains the app's own data or code, so it stays read-only.")
        conn.execute("UPDATE workspace_roots SET access = ? WHERE id = ?", (access, root_id))
    if label is not None:
        conn.execute("UPDATE workspace_roots SET label = ? WHERE id = ?", (label.strip()[:80] or None, root_id))
    conn.commit()
    return next(r for r in list_roots(conn) if r["id"] == root_id)


def remove_root(conn: sqlite3.Connection, root_id: int) -> None:
    row = conn.execute("SELECT builtin FROM workspace_roots WHERE id = ?", (root_id,)).fetchone()
    if not row:
        raise KeyError(root_id)
    if row["builtin"]:
        raise PolicyError("The agent's own workspace folder can't be removed.")
    conn.execute("DELETE FROM workspace_roots WHERE id = ?", (root_id,))
    conn.commit()


def ensure_workspace(conn: sqlite3.Connection, workspace: Path) -> Path:
    """Creates the agent's own folder (read and write) and records it as approved."""
    workspace.mkdir(parents=True, exist_ok=True)
    real = _real(workspace)
    readme = real / "README.txt"
    if not readme.exists():
        readme.write_text(
            "This folder belongs to My Personal AI's agent.\n\n"
            "The agent may read, create, rename and organise files here without asking.\n"
            "Replacing files, moving them to the Trash and anything outside this folder\n"
            "always waits for your approval in the Agent Centre.\n")
    conn.execute("UPDATE workspace_roots SET builtin = 0 WHERE builtin = 1 AND path != ?", (str(real),))
    conn.execute("""INSERT INTO workspace_roots (path, label, access, builtin) VALUES (?, 'Workspace', 'readwrite', 1)
                    ON CONFLICT(path) DO UPDATE SET builtin = 1, access = 'readwrite'""", (str(real),))
    conn.commit()
    return real
