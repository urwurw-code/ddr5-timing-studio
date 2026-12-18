"""Локальная база профилей XMP/EXPO на SQLite."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .constants import SlotId
from .model import PROFILE_SCHEMA, Profile

DB_SCHEMA_VERSION = 2
DATA_DIR_NAME = "DDR5TimingStudio_Data"


def default_data_dir() -> Path:
    env = os.environ.get("DDR5STUDIO_DATA_DIR")
    if env:
        return Path(env).expanduser()
    # В собранном приложении всё хранится рядом с EXE: папка DDR5TimingStudio_Data
    # содержит базу, резервные копии, темы, настройки и демо-файлы. Для исходников
    # (python run_studio.py) остаётся системный каталог, чтобы не мусорить рядом с Python.
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        portable = exe_dir / DATA_DIR_NAME
        try:
            portable.mkdir(parents=True, exist_ok=True)
            probe = portable / ".write-test"
            probe.write_text("ok", encoding="ascii")
            probe.unlink()
            return portable
        except OSError:
            pass  # папка рядом с EXE только для чтения — используем системный fallback
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "DDR5TimingStudio"
    return Path.home() / ".ddr5studio"


def default_db_path() -> Path:
    return default_data_dir() / "library.db"


def default_backup_dir() -> Path:
    return default_data_dir() / "backups"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def profile_fingerprint(profile: Profile) -> str:
    """Стабильный отпечаток содержимого профиля (без слота, имени и enabled)."""
    payload = {
        "format": profile.fmt,
        "tck_ps": profile.tck_ps,
        "timings": profile.timings,
        "voltages": [profile.vdd_mv, profile.vddq_mv, profile.vpp_mv, profile.vmemctrl_mv],
        "cl_mask": profile.cl_mask if profile.fmt == "xmp" else 0,
        "command_rate": profile.command_rate if profile.fmt == "xmp" else 0,
        "boost_flags": profile.boost_flags if profile.fmt == "xmp" else 0,
        "lowers": profile.lowers if profile.fmt == "xmp" else {},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class LibraryEntry:
    id: int
    fingerprint: str
    name: str
    format: str
    data_rate: int
    tck_ps: int
    cl_ticks: int
    cl_ns: float
    vdd_mv: int
    source_file: str
    source_slot: str
    part_number: str
    notes: str
    profile_json: str
    created_at: str
    updated_at: str

    @property
    def format_label(self) -> str:
        return "XMP 3.0" if self.format == "xmp" else "AMD EXPO"

    @property
    def profile(self) -> Profile:
        return Profile.from_dict(json.loads(self.profile_json))

    @property
    def subtitle(self) -> str:
        bits = [f"{self.data_rate} MT/s", f"CL {self.cl_ticks}"]
        if self.part_number:
            bits.append(self.part_number)
        if self.source_file:
            bits.append(self.source_file)
        return " · ".join(bits)

    def to_dict(self, include_profile: bool = True) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "format": self.format,
            "dataRateMtS": self.data_rate,
            "tckPs": self.tck_ps,
            "clTicks": self.cl_ticks,
            "clNs": round(self.cl_ns, 3),
            "vddMv": self.vdd_mv,
            "sourceFile": self.source_file,
            "sourceSlot": self.source_slot,
            "partNumber": self.part_number,
            "notes": self.notes,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }
        if include_profile:
            result["profile"] = json.loads(self.profile_json)
        return result


class ProfileLibrary:
    """Простая локальная библиотека. Все методы открывают короткое соединение."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.path), timeout=5)
        con.row_factory = sqlite3.Row
        return con

    @contextmanager
    def _db(self):
        con = self._connect()
        try:
            with con:
                yield con
        finally:
            con.close()

    def _initialize(self) -> None:
        with self._db() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    format TEXT NOT NULL CHECK(format IN ('xmp','expo')),
                    data_rate INTEGER NOT NULL DEFAULT 0,
                    tck_ps INTEGER NOT NULL DEFAULT 0,
                    cl_ticks INTEGER NOT NULL DEFAULT 0,
                    cl_ns REAL NOT NULL DEFAULT 0,
                    vdd_mv INTEGER NOT NULL DEFAULT 0,
                    source_file TEXT NOT NULL DEFAULT '',
                    source_slot TEXT NOT NULL DEFAULT '',
                    part_number TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    profile_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_profiles_format ON profiles(format)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_profiles_rate ON profiles(data_rate)")
            con.execute(f"PRAGMA user_version = {DB_SCHEMA_VERSION}")

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> LibraryEntry:
        return LibraryEntry(
            id=int(row["id"]),
            fingerprint=str(row["fingerprint"]),
            name=str(row["name"]),
            format=str(row["format"]),
            data_rate=int(row["data_rate"]),
            tck_ps=int(row["tck_ps"]),
            cl_ticks=int(row["cl_ticks"]),
            cl_ns=float(row["cl_ns"]),
            vdd_mv=int(row["vdd_mv"]),
            source_file=str(row["source_file"]),
            source_slot=str(row["source_slot"]),
            part_number=str(row["part_number"]),
            notes=str(row["notes"]),
            profile_json=str(row["profile_json"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def add(
        self,
        profile: Profile,
        *,
        name: str | None = None,
        source_file: str = "",
        source_slot: str = "",
        part_number: str = "",
        vendor: str = "",
        notes: str = "",
    ) -> tuple[LibraryEntry, bool]:
        """Сохранить профиль. Возвращает (запись, была_ли_создана_новая).

        Дубликат по содержимому не создаётся: возвращается существующая запись.
        """
        fingerprint = profile_fingerprint(profile)
        stored = profile.clone()
        if not stored.name and name:
            stored.name = name
        if name is None:
            name = profile.display_name
        if not name:
            name = f"{profile.label} · {profile.data_rate} MT/s · CL {profile.cl_ticks}"
        profile_json = json.dumps(stored.to_dict(include_raw=True), ensure_ascii=False)
        source_file = Path(source_file).name if source_file else ""
        extra_notes = f"Vendor ID: {vendor}" if vendor else ""
        if extra_notes and notes:
            notes = notes + " · " + extra_notes
        elif extra_notes:
            notes = extra_notes
        now = _now()
        with self._db() as con:
            existing = con.execute("SELECT * FROM profiles WHERE fingerprint = ?", (fingerprint,)).fetchone()
            if existing is not None:
                return self._row_to_entry(existing), False
            cur = con.execute(
                """
                INSERT INTO profiles (
                    fingerprint, name, format, data_rate, tck_ps, cl_ticks, cl_ns,
                    vdd_mv, source_file, source_slot, part_number, notes,
                    profile_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fingerprint,
                    name,
                    profile.fmt,
                    profile.data_rate,
                    profile.tck_ps,
                    profile.cl_ticks,
                    profile.cl_ns,
                    profile.vdd_mv,
                    source_file,
                    source_slot,
                    part_number,
                    notes,
                    profile_json,
                    now,
                    now,
                ),
            )
            row = con.execute("SELECT * FROM profiles WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_entry(row), True

    def get(self, entry_id: int) -> LibraryEntry | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM profiles WHERE id = ?", (int(entry_id),)).fetchone()
            return self._row_to_entry(row) if row is not None else None

    def list_entries(self, fmt: str | None = None, search: str = "") -> list[LibraryEntry]:
        with self._db() as con:
            rows = con.execute("SELECT * FROM profiles ORDER BY updated_at DESC, id DESC").fetchall()
        entries = [self._row_to_entry(r) for r in rows]
        if fmt in ("xmp", "expo"):
            entries = [e for e in entries if e.format == fmt]
        needle = search.strip().casefold()
        if needle:
            entries = [
                e
                for e in entries
                if needle
                in " ".join(
                    (e.name, e.format_label, str(e.data_rate), f"cl{e.cl_ticks}", e.part_number, e.source_file, e.notes)
                ).casefold()
            ]
        return entries

    def counts(self) -> dict[str, int]:
        with self._db() as con:
            rows = con.execute("SELECT format, COUNT(*) AS n FROM profiles GROUP BY format").fetchall()
        result = {"total": 0, "xmp": 0, "expo": 0}
        for row in rows:
            result[str(row["format"])] = int(row["n"])
            result["total"] += int(row["n"])
        return result

    def update(
        self,
        entry_id: int,
        *,
        name: str | None = None,
        notes: str | None = None,
    ) -> LibraryEntry | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM profiles WHERE id = ?", (int(entry_id),)).fetchone()
            if row is None:
                return None
            new_name = str(row["name"]) if name is None else name.strip() or str(row["name"])
            new_notes = str(row["notes"]) if notes is None else notes
            con.execute(
                "UPDATE profiles SET name = ?, notes = ?, updated_at = ? WHERE id = ?",
                (new_name, new_notes, _now(), int(entry_id)),
            )
            # get() открывает отдельное соединение, поэтому фиксируем изменения
            # до чтения результата (контекстный менеджер закоммитит позже).
            con.commit()
            return self.get(entry_id)

    def delete(self, entry_id: int) -> bool:
        with self._db() as con:
            cur = con.execute("DELETE FROM profiles WHERE id = ?", (int(entry_id),))
            return cur.rowcount > 0

    def clear(self) -> None:
        with self._db() as con:
            con.execute("DELETE FROM profiles")

    def export_json(self, path: str | Path) -> Path:
        target = Path(path)
        payload = {
            "schema": "ddr5studio/library-export/2.0",
            "exportedAt": _now(),
            "profileSchema": PROFILE_SCHEMA,
            "count": len(self.list_entries()),
            "profiles": [e.to_dict() for e in self.list_entries()],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def import_json(self, path: str | Path) -> int:
        """Импортировать записи из JSON, созданного export_json. Возвращает число новых."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data.get("profiles", []) if isinstance(data, dict) else data
        added = 0
        for item in items:
            try:
                prof_data = item["profile"] if "profile" in item else item
                profile = Profile.from_dict(prof_data)
                if not profile.is_meaningful:
                    continue
                _, created = self.add(
                    profile,
                    name=item.get("name") if "profile" in item else None,
                    source_file=item.get("sourceFile", ""),
                    source_slot=item.get("sourceSlot", ""),
                    part_number=item.get("partNumber", ""),
                    notes=item.get("notes", ""),
                )
                if created:
                    added += 1
            except Exception:
                continue
        return added
