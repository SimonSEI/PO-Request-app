"""SQLite FTS5 index over the pump library on PUMP_LIBRARY_DIR.

The library is not in the git repo. A missing directory is not fatal: search
tools say the library is not mounted, and the bundled safety text still loads.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path


_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_CODE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,24})\s+[—–\-]\s+")
_PAGE = re.compile(r"pdf\s*p(?:age)?\s*(\d+)", re.IGNORECASE)
_FTS_WORD = re.compile(r"[A-Za-z0-9]{2,}")


def _brand(path: Path) -> str:
    parts = [p.lower() for p in path.parts]
    if "fault-codes" in parts:
        return path.stem.split("-")[0]
    if "manuals" in parts:
        idx = parts.index("manuals")
        if idx + 1 < len(parts):
            return path.parts[idx + 1]
    return ""


def _kind(path: Path) -> str:
    text = "/".join(path.parts).lower()
    if "fault-codes" in text:
        return "fault"
    if "site-equipment" in text or "/sites/" in f"/{text}":
        return "site"
    if "/manuals/" in f"/{text}" or text.startswith("manuals/"):
        return "manual"
    return "guide"


def _chunks_markdown(path: Path, root: Path) -> list[dict]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    sections: list[tuple[str, list[str]]] = []
    title = path.stem
    buf: list[str] = []
    for line in raw.splitlines():
        heading = _HEADING.match(line)
        if heading:
            if buf:
                sections.append((title, buf))
            title = heading.group(2).strip()
            buf = []
        else:
            buf.append(line)
    if buf:
        sections.append((title, buf))
    rel = str(path.relative_to(root))
    brand = _brand(path.relative_to(root))
    kind = _kind(path.relative_to(root))
    docs = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body and not heading:
            continue
        code_match = _CODE.match(heading)
        page_match = _PAGE.search(heading) or _PAGE.search(body[:400])
        docs.append({
            "title": heading[:200],
            "body": body[:8000],
            "path": rel,
            "page": int(page_match.group(1)) if page_match else None,
            "kind": kind,
            "code": code_match.group(1).upper() if code_match else "",
            "brand": brand,
        })
    return docs


def _chunks_text(path: Path, root: Path) -> list[dict]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    rel = str(path.relative_to(root))
    brand = _brand(path.relative_to(root))
    pages = raw.split("\f")
    docs = []
    for index, page in enumerate(pages, start=1):
        body = page.strip()
        if not body:
            continue
        docs.append({
            "title": path.stem.replace("_", " ")[:200],
            "body": body[:8000],
            "path": rel,
            "page": index,
            "kind": "manual",
            "code": "",
            "brand": brand,
        })
    return docs


def iter_docs(root: Path) -> list[dict]:
    docs: list[dict] = []
    if not root.is_dir():
        return docs
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".md":
            docs.extend(_chunks_markdown(path, root))
        elif path.suffix.lower() == ".txt" and "text" in path.parts:
            docs.extend(_chunks_text(path, root))
        # JSON snapshots (Argos alarm baselines) are not indexed. They are not live
        # and must not be cited as a current reading.
    return docs


def _manifest(root: Path) -> str:
    rows = []
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".md", ".txt"}:
                stat = path.stat()
                rows.append(f"{path.relative_to(root)}:{stat.st_size}:{stat.st_mtime_ns}")
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def build_index(library_dir: Path, db_path: Path, *, force: bool = False) -> dict:
    library_dir = Path(library_dir)
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    digest = _manifest(library_dir) if library_dir.is_dir() else ""
    if db_path.exists() and not force:
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key='manifest'"
            ).fetchone() if _has_meta(conn) else None
            count = conn.execute("SELECT count(*) FROM docs_fts").fetchone()[0] if _has_fts(conn) else 0
        except sqlite3.OperationalError:
            row, count = None, 0
        finally:
            conn.close()
        if row and row[0] == digest and count:
            return {"docs": count, "skipped": True, "mounted": library_dir.is_dir()}

    docs = iter_docs(library_dir) if library_dir.is_dir() else []
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TABLE IF EXISTS docs_fts")
        conn.execute("DROP TABLE IF EXISTS meta")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            """
            CREATE VIRTUAL TABLE docs_fts USING fts5(
                title, body,
                path UNINDEXED,
                page UNINDEXED,
                kind UNINDEXED,
                code UNINDEXED,
                brand UNINDEXED,
                tokenize = "unicode61"
            )
            """
        )
        conn.executemany(
            "INSERT INTO docs_fts (title, body, path, page, kind, code, brand) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (d["title"], d["body"], d["path"], d["page"] if d["page"] is not None else "", d["kind"], d["code"], d["brand"])
                for d in docs
            ],
        )
        conn.execute("INSERT INTO meta (key, value) VALUES ('manifest', ?)", (digest,))
        conn.commit()
    finally:
        conn.close()
    return {"docs": len(docs), "skipped": False, "mounted": library_dir.is_dir()}


def _has_meta(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    return bool(row)


def _has_fts(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs_fts'").fetchone()
    return bool(row)


def fts_query(text: str) -> str | None:
    words = _FTS_WORD.findall(text or "")[:8]
    if not words:
        return None
    return " OR ".join('"' + word.replace('"', "") + '"' for word in words)


def _cite(row: sqlite3.Row) -> str:
    page = row["page"]
    where = row["path"]
    if page not in ("", None):
        return f"{row['title']} — {where}, pdf p{page}"
    return f"{row['title']} — {where}"


def _row_dict(row: sqlite3.Row) -> dict:
    page = row["page"]
    return {
        "title": row["title"],
        "path": row["path"],
        "page": int(page) if str(page).isdigit() else None,
        "kind": row["kind"],
        "code": row["code"],
        "brand": row["brand"],
        "excerpt": (row["body"] or "")[:500],
        "citation": _cite(row),
    }


class Library:
    def __init__(self, library_dir: str, db_path: Path):
        self.library_dir = Path(library_dir) if library_dir else None
        self.db_path = Path(db_path)
        self.status = {"docs": 0, "skipped": False, "mounted": False}

    def rebuild(self, *, force: bool = False) -> dict:
        if not self.library_dir:
            self.status = {"docs": 0, "skipped": False, "mounted": False}
            return self.status
        self.status = build_index(self.library_dir, self.db_path, force=force)
        return self.status

    def _connect(self) -> sqlite3.Connection | None:
        if not self.db_path.exists():
            return None
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def search(self, query: str, limit: int = 5) -> dict:
        match = fts_query(query)
        if not match:
            return {"results": [], "note": "Empty search. Say what to look up."}
        conn = self._connect()
        if conn is None:
            return {"results": [], "note": "The pump library is not mounted. Say you are unsure. Do not invent a page."}
        try:
            rows = conn.execute(
                """
                SELECT title, body, path, page, kind, code, brand
                FROM docs_fts
                WHERE docs_fts MATCH ?
                LIMIT ?
                """,
                (match, int(limit)),
            ).fetchall()
        except sqlite3.OperationalError:
            return {"results": [], "note": "The pump library index is not ready. Say you are unsure."}
        finally:
            conn.close()
        if not rows:
            return {
                "results": [],
                "note": "No source in the pump library matches. Say you are unsure. Do not invent a manual page.",
            }
        return {"results": [_row_dict(row) for row in rows]}

    def fault_code(self, code: str, brand: str = "") -> dict:
        wanted = (code or "").strip().upper()
        if not wanted:
            return {"results": [], "note": "No fault code was given."}
        conn = self._connect()
        if conn is None:
            return {"results": [], "note": "The pump library is not mounted. Say you are unsure. Do not guess the fault."}
        try:
            rows = conn.execute(
                "SELECT title, body, path, page, kind, code, brand FROM docs_fts WHERE code = ?",
                (wanted,),
            ).fetchall()
        finally:
            conn.close()
        if brand:
            brand_l = brand.lower()
            rows = [row for row in rows if brand_l in (row["brand"] or "").lower() or brand_l in (row["path"] or "").lower()]
        if not rows:
            return {
                "results": [],
                "note": f"No library entry for fault {wanted}. Say you are unsure. Do not invent the cause.",
            }
        return {"results": [_row_dict(row) for row in rows[:8]]}

    def site_equipment(self, name: str, limit: int = 6) -> dict:
        match = fts_query(name)
        if not match:
            return {"results": [], "note": "No site name."}
        conn = self._connect()
        if conn is None:
            return {"results": [], "note": "The pump library is not mounted."}
        try:
            rows = conn.execute(
                """
                SELECT title, body, path, page, kind, code, brand
                FROM docs_fts
                WHERE docs_fts MATCH ? AND kind = 'site'
                LIMIT ?
                """,
                (match, int(limit)),
            ).fetchall()
        finally:
            conn.close()
        if not rows:
            return {"results": [], "note": f"No equipment notes for {name}."}
        return {"results": [_row_dict(row) for row in rows]}


def load_guide(library_dir: str | None, bundled: Path, *relative: str) -> str:
    """Prefer the volume copy of a guide, then the copy shipped with the service."""
    if library_dir:
        candidate = Path(library_dir).joinpath(*relative)
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace")
    fallback = bundled.joinpath(relative[-1])
    if fallback.is_file():
        return fallback.read_text(encoding="utf-8", errors="replace")
    return ""
