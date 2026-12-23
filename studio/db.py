"""SQLite storage for projects, generations and images."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refs (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, file TEXT NOT NULL, mime TEXT NOT NULL,
  width INTEGER, height INTEGER);
CREATE TABLE IF NOT EXISTS generations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, prompt TEXT NOT NULL, model TEXT NOT NULL,
  aspect TEXT NOT NULL, size TEXT NOT NULL, refs TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS images (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  generation_id INTEGER NOT NULL REFERENCES generations(id),
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'pending', error TEXT, error_kind TEXT,
  file TEXT, mime TEXT, width INTEGER, height INTEGER,
  saved INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS styles (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, guide TEXT NOT NULL DEFAULT '',
  refs TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS images_project ON images(project_id);
"""


# Added after the first release, so existing libraries are upgraded on launch.
# parent_id/root_id are image ids: what a version was made from, and the first image in its line.
# scene and light are only set on lifestyle photos. roles says what each reference is for: {"style": [ref ids]}.
ADDED_COLUMNS = {
    "tee": "TEXT", "style_id": "INTEGER", "mode": "TEXT", "parent_id": "INTEGER", "root_id": "INTEGER",
    "scene": "TEXT", "light": "TEXT", "roles": "TEXT",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(str(config.LIBRARY / "studio.db"), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init() -> None:
    config.ensure_dirs()
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(generations)")]
        for name, kind in ADDED_COLUMNS.items():
            if name not in columns:
                conn.execute("ALTER TABLE generations ADD COLUMN %s %s" % (name, kind))
        conn.execute(
            "UPDATE images SET status='failed', error_kind='interrupted', "
            "error='The studio was closed before this finished.' WHERE status='pending'"
        )
        if "ungraded" not in [row["name"] for row in conn.execute("PRAGMA table_info(images)")]:
            conn.execute("ALTER TABLE images ADD COLUMN ungraded TEXT")  # Google's own file, before the photo grade
        # Deletes can be undone while the app is open; files go on the next launch.
        gone = conn.execute("SELECT id, file, ungraded FROM images WHERE deleted=1").fetchall()
        conn.execute("DELETE FROM images WHERE deleted=1")
    for row in gone:
        if row["file"]:
            (config.IMAGES / row["file"]).unlink(missing_ok=True)
            (config.THUMBS / ("%d.webp" % row["id"])).unlink(missing_ok=True)
        if row["ungraded"]:
            (config.IMAGES / row["ungraded"]).unlink(missing_ok=True)
