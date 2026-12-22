"""Единая база полных образов SPD (1024 байта) в общем library.db.

Каждая запись — полноценный файл SPD (BLOB) с метаданными, тегами, заметками,
избранным и историей ревизий. Таблица spd_images живёт в той же SQLite-базе,
что и база XMP/EXPO-профилей.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .constants import ALL_SLOTS
from .model import Profile
from .spd import SpdFile


class SpdLibraryError(RuntimeError):
    """Ошибка операций с базой SPD."""


@dataclass
class SpdImageRevision:
    id: int
    image_id: int
    revision: int
    sha256: str
    size: int
    name: str
    created_at: str
    note: str


@dataclass
class SpdImage:
    id: int
    name: str
    description: str
    tags: list[str]
    notes: str
    category: str
    favorite: bool
    size: int
    sha256: str
    source_file: str
    source_path: str
    created_at: str
    updated_at: str
    revision: int
    part_number: str
    dram_vendor: str
    spd_vendor: str
    serial_number: str
    dram_density_gb: int
    base_rate: int
    xmp_count: int
    expo_count: int
    base_crc_ok: bool
    xmp_crc_ok: bool
    expo_crc_ok: bool
    data: bytes | None = field(default=None, repr=False)

    @property
    def created_date(self) -> str:
        return self.created_at[:10] if self.created_at else ""

    @property
    def updated_date(self) -> str:
        return self.updated_at[:10] if self.updated_at else ""

    @property
    def profiles_total(self) -> int:
        return self.xmp_count + self.expo_count

    @property
    def tags_text(self) -> str:
        return ", ".join(self.tags)

    @property
    def crc_ok(self) -> bool:
        return bool(self.base_crc_ok and self.xmp_crc_ok and self.expo_crc_ok)

    @property
    def crc_summary(self) -> str:
        bits = ["JEDEC " + ("OK" if self.base_crc_ok else "ERR")]
        if self.xmp_count:
            bits.append("XMP " + ("OK" if self.xmp_crc_ok else "ERR"))
        if self.expo_count:
            bits.append("EXPO " + ("OK" if self.expo_crc_ok else "ERR"))
        return " · ".join(bits)

    @property
    def subtitle(self) -> str:
        bits = [f"{self.base_rate} MT/s", f"{self.dram_density_gb} Гбит"]
        if self.part_number:
            bits.append(self.part_number)
        return " · ".join(bits)

    def to_dict(self, include_data: bool = False, include_history: bool = False, history: list[dict] | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "tags": self.tags,
            "notes": self.notes,
            "category": self.category,
            "favorite": self.favorite,
            "size": self.size,
            "sha256": self.sha256,
            "sourceFile": self.source_file,
            "sourcePath": self.source_path,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "revision": self.revision,
            "partNumber": self.part_number,
            "dramVendor": self.dram_vendor,
            "spdVendor": self.spd_vendor,
            "serialNumber": self.serial_number,
            "dramDensityGb": self.dram_density_gb,
            "baseRate": self.base_rate,
            "xmpCount": self.xmp_count,
            "expoCount": self.expo_count,
            "baseCrcOk": self.base_crc_ok,
            "xmpCrcOk": self.xmp_crc_ok,
            "expoCrcOk": self.expo_crc_ok,
        }
        if include_data and self.data is not None:
            d["dataBase64"] = base64.b64encode(self.data).decode("ascii")
        if include_history:
            d["history"] = history or []
        return d


@dataclass
class SpdImageImportReport:
    added: int = 0
    duplicates: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class SpdImageVerifyResult:
    ok: bool
    sha_ok: bool
    valid_spd: bool
    base_crc_ok: bool
    xmp_crc_ok: bool
    expo_crc_ok: bool
    issues: list[str] = field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _tags_to_json(tags: Any) -> str:
    if isinstance(tags, str):
        items = re.split(r"[,;\n]+", tags)
    elif isinstance(tags, Iterable):
        items = [str(x) for x in tags]
    else:
        items = []
    seen: set[str] = set()
    clean: list[str] = []
    for item in items:
        item = item.strip()
        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            clean.append(item)
    return json.dumps(clean, ensure_ascii=False)


def _tags_from_json(value: str) -> list[str]:
    try:
        x = json.loads(value or "[]")
        return [str(i) for i in x] if isinstance(x, list) else []
    except Exception:
        return []


def _analyze(data: bytes) -> dict[str, Any]:
    if not isinstance(data, (bytes, bytearray)):
        raise SpdLibraryError("Данные SPD должны быть байтами.")
    data = bytes(data)
    if len(data) != 1024 or len(data) < 3 or data[2] != 0x12:
        raise SpdLibraryError("Ожидается 1024-байтный образ DDR5 SPD (байт типа памяти 0x12).")
    try:
        spd = SpdFile(data)
    except Exception as exc:
        raise SpdLibraryError(f"Некорректный образ DDR5 SPD: {exc}") from exc
    profiles = spd.profiles
    xmp = [p for p in profiles if p.fmt == "xmp"]
    expo = [p for p in profiles if p.fmt == "expo"]
    return {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "part_number": spd.part_number,
        "dram_vendor": spd.dram_manufacturer_id,
        "spd_vendor": spd.module_manufacturer_id,
        "serial_number": spd.serial_number,
        "dram_density_gb": int(spd.density_gb),
        "base_rate": int(spd.base_rate),
        "xmp_count": len(xmp),
        "expo_count": len(expo),
        "base_crc_ok": int(bool(spd.base_crc_ok)),
        "xmp_crc_ok": int(bool(spd.xmp_header_crc_ok) and all(bool(getattr(p, "crc_ok", True)) for p in xmp)),
        "expo_crc_ok": int(bool(spd.expo_crc_ok) and all(bool(getattr(p, "crc_ok", True)) for p in expo)),
    }


class SpdImageLibrary:
    """CRUD, поиск, версии, импорт/экспорт полных образов SPD."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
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
                CREATE TABLE IF NOT EXISTS spd_images (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '',
                    favorite INTEGER NOT NULL DEFAULT 0,
                    data BLOB NOT NULL,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    source_file TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    part_number TEXT NOT NULL DEFAULT '',
                    dram_vendor TEXT NOT NULL DEFAULT '',
                    spd_vendor TEXT NOT NULL DEFAULT '',
                    serial_number TEXT NOT NULL DEFAULT '',
                    dram_density_gb INTEGER NOT NULL DEFAULT 0,
                    base_rate INTEGER NOT NULL DEFAULT 0,
                    xmp_count INTEGER NOT NULL DEFAULT 0,
                    expo_count INTEGER NOT NULL DEFAULT 0,
                    base_crc_ok INTEGER NOT NULL DEFAULT 0,
                    xmp_crc_ok INTEGER NOT NULL DEFAULT 0,
                    expo_crc_ok INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS spd_image_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    image_id INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    data BLOB NOT NULL,
                    sha256 TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(image_id, revision)
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_spd_images_name ON spd_images(name)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_spd_images_sha ON spd_images(sha256)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_spd_images_updated ON spd_images(updated_at)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_spd_history_image ON spd_image_history(image_id)")

    @staticmethod
    def _row_to_image(row: sqlite3.Row, with_data: bool = False) -> SpdImage:
        return SpdImage(
            id=int(row["id"]),
            name=str(row["name"]),
            description=str(row["description"] or ""),
            tags=_tags_from_json(str(row["tags_json"] or "[]")),
            notes=str(row["notes"] or ""),
            category=str(row["category"] or ""),
            favorite=bool(row["favorite"]),
            size=int(row["size"]),
            sha256=str(row["sha256"]),
            source_file=str(row["source_file"] or ""),
            source_path=str(row["source_path"] or ""),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            revision=int(row["revision"]),
            part_number=str(row["part_number"] or ""),
            dram_vendor=str(row["dram_vendor"] or ""),
            spd_vendor=str(row["spd_vendor"] or ""),
            serial_number=str(row["serial_number"] or ""),
            dram_density_gb=int(row["dram_density_gb"] or 0),
            base_rate=int(row["base_rate"] or 0),
            xmp_count=int(row["xmp_count"] or 0),
            expo_count=int(row["expo_count"] or 0),
            base_crc_ok=bool(row["base_crc_ok"]),
            xmp_crc_ok=bool(row["xmp_crc_ok"]),
            expo_crc_ok=bool(row["expo_crc_ok"]),
            data=bytes(row["data"]) if with_data else None,
        )

    @staticmethod
    def _unique_name(con: sqlite3.Connection, desired: str, exclude_id: int | None = None) -> str:
        desired = desired.strip() or "DDR5 SPD"
        rows = con.execute("SELECT id, name FROM spd_images").fetchall()
        used = {str(r["name"]).casefold() for r in rows if int(r["id"]) != exclude_id}
        if desired.casefold() not in used:
            return desired
        base = desired
        m = re.match(r"^(.*?)(?:\s*\((\d+)\))$", desired)
        if m and m.group(2):
            base = m.group(1).strip()
        n = 2
        while f"{base} ({n})".casefold() in used:
            n += 1
        return f"{base} ({n})"

    def _assert_name_free(self, con: sqlite3.Connection, name: str, exclude_id: int | None = None) -> None:
        rows = con.execute("SELECT id, name FROM spd_images").fetchall()
        for r in rows:
            if int(r["id"]) != exclude_id and str(r["name"]).casefold() == name.casefold():
                raise SpdLibraryError(f"Запись с именем «{name}» уже существует.")

    def add(
        self,
        data: bytes | bytearray,
        *,
        name: str | None = None,
        description: str = "",
        tags: Any = None,
        notes: str = "",
        category: str = "",
        favorite: bool = False,
        source_file: str = "",
        source_path: str = "",
        change_note: str = "Начальная версия",
    ) -> SpdImage:
        data = bytes(data)
        meta = _analyze(data)
        desired = (name or "").strip()
        if not desired:
            desired = meta["part_number"].strip() or (Path(source_file).stem if source_file else "") or f"DDR5 SPD {meta['sha256'][:8]}"
        now = _now()
        with self._db() as con:
            unique = self._unique_name(con, desired)
            cur = con.execute(
                """
                INSERT INTO spd_images (
                    name, description, tags_json, notes, category, favorite, data, size, sha256,
                    source_file, source_path, created_at, updated_at, revision,
                    part_number, dram_vendor, spd_vendor, serial_number, dram_density_gb, base_rate,
                    xmp_count, expo_count, base_crc_ok, xmp_crc_ok, expo_crc_ok
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    unique, description.strip(), _tags_to_json(tags), notes, category.strip(), int(bool(favorite)),
                    data, meta["size"], meta["sha256"], source_file, source_path, now, now,
                    meta["part_number"], meta["dram_vendor"], meta["spd_vendor"], meta["serial_number"],
                    meta["dram_density_gb"], meta["base_rate"], meta["xmp_count"], meta["expo_count"],
                    meta["base_crc_ok"], meta["xmp_crc_ok"], meta["expo_crc_ok"],
                ),
            )
            image_id = int(cur.lastrowid)
            con.execute(
                "INSERT INTO spd_image_history (image_id, revision, data, sha256, size, name, note, created_at) VALUES (?, 1, ?, ?, ?, ?, ?, ?)",
                (image_id, data, meta["sha256"], meta["size"], unique, change_note, now),
            )
            row = con.execute("SELECT * FROM spd_images WHERE id = ?", (image_id,)).fetchone()
            return self._row_to_image(row)

    def get(self, image_id: int, *, with_data: bool = False) -> SpdImage | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM spd_images WHERE id = ?", (int(image_id),)).fetchone()
            return self._row_to_image(row, with_data=with_data) if row is not None else None

    def data(self, image_id: int) -> bytes | None:
        with self._db() as con:
            row = con.execute("SELECT data FROM spd_images WHERE id = ?", (int(image_id),)).fetchone()
            return bytes(row["data"]) if row is not None else None

    def list_images(
        self,
        search: str = "",
        *,
        favorite: bool | None = None,
        category: str | None = None,
        has_xmp: bool | None = None,
        has_expo: bool | None = None,
        tag: str | None = None,
        sort: str = "updated_desc",
    ) -> list[SpdImage]:
        with self._db() as con:
            rows = con.execute("SELECT * FROM spd_images").fetchall()
        images = [self._row_to_image(r, with_data=False) for r in rows]
        needle = search.strip().casefold()
        if favorite is not None:
            images = [x for x in images if x.favorite == bool(favorite)]
        if category:
            cf = category.casefold()
            images = [x for x in images if x.category.casefold() == cf]
        if has_xmp is not None:
            images = [x for x in images if (x.xmp_count > 0) == bool(has_xmp)]
        if has_expo is not None:
            images = [x for x in images if (x.expo_count > 0) == bool(has_expo)]
        if tag:
            tf = tag.casefold()
            images = [x for x in images if any(t.casefold() == tf for t in x.tags)]
        if needle:
            def hay(x: SpdImage) -> str:
                return " ".join((
                    x.name, x.description, x.tags_text, x.notes, x.category, x.part_number,
                    x.serial_number, x.dram_vendor, x.spd_vendor, x.source_file, x.source_path, x.sha256,
                    str(x.base_rate), str(x.revision),
                )).casefold()
            images = [x for x in images if needle in hay(x)]
        key = {
            "updated_desc": lambda x: (x.updated_at, x.id), "updated_asc": lambda x: (x.updated_at, x.id),
            "created_desc": lambda x: (x.created_at, x.id), "created_asc": lambda x: (x.created_at, x.id),
            "name": lambda x: x.name.casefold(), "name_desc": lambda x: x.name.casefold(),
            "rate_desc": lambda x: (x.base_rate, x.name.casefold()), "rate_asc": lambda x: (x.base_rate, x.name.casefold()),
            "revision_desc": lambda x: (x.revision, x.updated_at),
        }.get(sort or "updated_desc", lambda x: (x.updated_at, x.id))
        reverse = sort not in ("updated_asc", "created_asc", "name", "rate_asc")
        return sorted(images, key=key, reverse=reverse)

    def counts(self) -> dict[str, int]:
        with self._db() as con:
            row = con.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(favorite),0) AS favorites, "
                "COALESCE(SUM(CASE WHEN xmp_count>0 THEN 1 ELSE 0 END),0) AS xmp, "
                "COALESCE(SUM(CASE WHEN expo_count>0 THEN 1 ELSE 0 END),0) AS expo, "
                "COALESCE(SUM(revision),0) AS revisions, COALESCE(SUM(size),0) AS total_size "
                "FROM spd_images"
            ).fetchone()
        return {k: int(row[k]) for k in ("total", "favorites", "xmp", "expo", "revisions", "total_size")}

    def categories(self) -> list[str]:
        with self._db() as con:
            rows = con.execute("SELECT DISTINCT category FROM spd_images WHERE category <> '' ORDER BY category").fetchall()
        return [str(r["category"]) for r in rows]

    def all_tags(self) -> list[str]:
        tags: dict[str, str] = {}
        for image in self.list_images():
            for tag in image.tags:
                tags.setdefault(tag.casefold(), tag)
        return sorted(tags.values(), key=str.casefold)

    def update_metadata(
        self,
        image_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        tags: Any = None,
        notes: str | None = None,
        category: str | None = None,
        favorite: bool | None = None,
    ) -> SpdImage | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM spd_images WHERE id = ?", (int(image_id),)).fetchone()
            if row is None:
                return None
            new_name = str(row["name"]) if name is None else str(name).strip()
            if not new_name:
                raise SpdLibraryError("Название записи не может быть пустым.")
            if new_name != str(row["name"]):
                self._assert_name_free(con, new_name, int(image_id))
            new_desc = str(row["description"]) if description is None else description.strip()
            new_tags = str(row["tags_json"]) if tags is None else _tags_to_json(tags)
            new_notes = str(row["notes"]) if notes is None else notes
            new_cat = str(row["category"]) if category is None else category.strip()
            new_fav = int(bool(row["favorite"])) if favorite is None else int(bool(favorite))
            con.execute(
                "UPDATE spd_images SET name=?, description=?, tags_json=?, notes=?, category=?, favorite=?, updated_at=? WHERE id=?",
                (new_name, new_desc, new_tags, new_notes, new_cat, new_fav, _now(), int(image_id)),
            )
            con.commit()
            return self.get(image_id)

    def rename(self, image_id: int, new_name: str) -> SpdImage | None:
        return self.update_metadata(image_id, name=new_name)

    def set_favorite(self, image_id: int, favorite: bool | None = None) -> SpdImage | None:
        image = self.get(image_id)
        if image is None:
            return None
        return self.update_metadata(image_id, favorite=(not image.favorite if favorite is None else bool(favorite)))

    def update_content(
        self,
        image_id: int,
        data: bytes | bytearray,
        *,
        name: str | None = None,
        description: str | None = None,
        tags: Any = None,
        notes: str | None = None,
        category: str | None = None,
        favorite: bool | None = None,
        change_note: str = "",
    ) -> tuple[SpdImage | None, bool]:
        data = bytes(data)
        meta = _analyze(data)
        with self._db() as con:
            row = con.execute("SELECT * FROM spd_images WHERE id = ?", (int(image_id),)).fetchone()
            if row is None:
                return None, False
            new_name = str(row["name"]) if name is None else str(name).strip()
            if not new_name:
                raise SpdLibraryError("Название записи не может быть пустым.")
            if new_name != str(row["name"]):
                self._assert_name_free(con, new_name, int(image_id))
            new_desc = str(row["description"]) if description is None else description.strip()
            new_tags = str(row["tags_json"]) if tags is None else _tags_to_json(tags)
            new_notes = str(row["notes"]) if notes is None else notes
            new_cat = str(row["category"]) if category is None else category.strip()
            new_fav = int(bool(row["favorite"])) if favorite is None else int(bool(favorite))
            changed = meta["sha256"] != str(row["sha256"])
            now = _now()
            if changed:
                new_rev = int(row["revision"]) + 1
                con.execute(
                    "UPDATE spd_images SET name=?, description=?, tags_json=?, notes=?, category=?, favorite=?, "
                    "data=?, size=?, sha256=?, updated_at=?, revision=?, part_number=?, dram_vendor=?, spd_vendor=?, "
                    "serial_number=?, dram_density_gb=?, base_rate=?, xmp_count=?, expo_count=?, base_crc_ok=?, xmp_crc_ok=?, expo_crc_ok=? WHERE id=?",
                    (
                        new_name, new_desc, new_tags, new_notes, new_cat, new_fav,
                        data, meta["size"], meta["sha256"], now, new_rev,
                        meta["part_number"], meta["dram_vendor"], meta["spd_vendor"], meta["serial_number"],
                        meta["dram_density_gb"], meta["base_rate"], meta["xmp_count"], meta["expo_count"],
                        meta["base_crc_ok"], meta["xmp_crc_ok"], meta["expo_crc_ok"], int(image_id),
                    ),
                )
                con.execute(
                    "INSERT INTO spd_image_history (image_id, revision, data, sha256, size, name, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (int(image_id), new_rev, data, meta["sha256"], meta["size"], new_name, change_note or "Новая версия", now),
                )
            else:
                con.execute(
                    "UPDATE spd_images SET name=?, description=?, tags_json=?, notes=?, category=?, favorite=?, updated_at=? WHERE id=?",
                    (new_name, new_desc, new_tags, new_notes, new_cat, new_fav, now, int(image_id)),
                )
            con.commit()
            return self.get(image_id), changed

    def duplicate(self, image_id: int, *, name: str | None = None, copy_favorite: bool = False) -> SpdImage | None:
        image = self.get(image_id, with_data=True)
        if image is None or image.data is None:
            return None
        new_name = name.strip() if name and name.strip() else f"{image.name} — копия"
        return self.add(
            image.data, name=new_name, description=image.description, tags=list(image.tags), notes=image.notes,
            category=image.category, favorite=(image.favorite if copy_favorite else False),
            source_file=image.source_file, source_path=image.source_path, change_note="Копия записи",
        )

    def delete(self, image_id: int) -> bool:
        with self._db() as con:
            con.execute("DELETE FROM spd_image_history WHERE image_id = ?", (int(image_id),))
            cur = con.execute("DELETE FROM spd_images WHERE id = ?", (int(image_id),))
            return cur.rowcount > 0

    def delete_many(self, ids: Iterable[int]) -> int:
        n = 0
        with self._db() as con:
            for i in {int(x) for x in ids}:
                con.execute("DELETE FROM spd_image_history WHERE image_id = ?", (i,))
                cur = con.execute("DELETE FROM spd_images WHERE id = ?", (i,))
                n += cur.rowcount
        return n

    def clear(self) -> None:
        with self._db() as con:
            con.execute("DELETE FROM spd_image_history")
            con.execute("DELETE FROM spd_images")

    def history(self, image_id: int) -> list[SpdImageRevision]:
        with self._db() as con:
            rows = con.execute(
                "SELECT id, image_id, revision, sha256, size, name, note, created_at FROM spd_image_history WHERE image_id = ? ORDER BY revision DESC",
                (int(image_id),),
            ).fetchall()
        return [SpdImageRevision(int(r["id"]), int(r["image_id"]), int(r["revision"]), str(r["sha256"]), int(r["size"]), str(r["name"]), str(r["created_at"]), str(r["note"])) for r in rows]

    def revision_data(self, history_id: int) -> bytes | None:
        with self._db() as con:
            row = con.execute("SELECT data FROM spd_image_history WHERE id = ?", (int(history_id),)).fetchone()
            return bytes(row["data"]) if row is not None else None

    def restore_revision(self, image_id: int, history_id: int) -> SpdImage | None:
        rev = next((r for r in self.history(image_id) if r.id == int(history_id)), None)
        if rev is None:
            return None
        data = self.revision_data(rev.id)
        if data is None:
            return None
        image, _changed = self.update_content(image_id, data, change_note=f"Восстановлена ревизия {rev.revision}")
        return image

    def verify(self, image_id: int) -> SpdImageVerifyResult:
        image = self.get(image_id, with_data=True)
        if image is None or image.data is None:
            return SpdImageVerifyResult(False, False, False, False, False, False, ["Запись не найдена"])
        issues: list[str] = []
        sha_ok = hashlib.sha256(image.data).hexdigest() == image.sha256
        if not sha_ok:
            issues.append("SHA-256 содержимого не совпадает с сохранённым")
        valid = len(image.data) == 1024 and len(image.data) >= 3 and image.data[2] == 0x12
        base_ok = xmp_ok = expo_ok = False
        if not valid:
            issues.append("Образ не является 1024-байтным DDR5 SPD")
        else:
            try:
                spd = SpdFile(image.data)
                base_ok = bool(spd.base_crc_ok)
                xmp_ok = bool(spd.xmp_header_crc_ok) and all(bool(getattr(p, "crc_ok", True)) for p in spd.profiles if p.fmt == "xmp")
                expo_ok = bool(spd.expo_crc_ok) and all(bool(getattr(p, "crc_ok", True)) for p in spd.profiles if p.fmt == "expo")
                if not base_ok:
                    issues.append("CRC JEDEC неверен")
                if not xmp_ok:
                    issues.append("CRC XMP неверен")
                if not expo_ok:
                    issues.append("CRC EXPO неверен")
            except Exception as exc:
                issues.append(f"Ошибка разбора SPD: {exc}")
        return SpdImageVerifyResult(bool(sha_ok and valid and base_ok and xmp_ok and expo_ok), sha_ok, valid, base_ok, xmp_ok, expo_ok, issues)

    def import_files(self, paths: Iterable[str | Path], *, category: str = "", tags: Any = None, notes: str = "") -> SpdImageImportReport:
        report = SpdImageImportReport()
        existing = {x.sha256 for x in self.list_images()}
        for p in paths:
            path = Path(p)
            try:
                data = path.read_bytes()
                meta = _analyze(data)
                if meta["sha256"] in existing:
                    report.duplicates += 1
                    continue
                self.add(data, name=path.stem, category=category, tags=tags, notes=notes, source_file=path.name, source_path=str(path), change_note="Импорт файла")
                existing.add(meta["sha256"])
                report.added += 1
            except Exception as exc:
                report.errors.append(f"{path.name}: {exc}")
        return report

    def export_file(self, image_id: int, destination: str | Path) -> Path:
        data = self.data(image_id)
        if data is None:
            raise SpdLibraryError("Запись не найдена.")
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest

    @staticmethod
    def _safe_filename(name: str) -> str:
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
        return name or "SPD"

    def export_files(self, ids: Iterable[int], destination_dir: str | Path) -> list[Path]:
        folder = Path(destination_dir)
        folder.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        exported: list[Path] = []
        for image_id in ids:
            image = self.get(image_id, with_data=True)
            if image is None or image.data is None:
                continue
            base = self._safe_filename(image.name)
            filename = base + ".spd"
            n = 2
            while filename.casefold() in used or (folder / filename).exists():
                filename = f"{base} ({n}).spd"
                n += 1
            used.add(filename.casefold())
            path = folder / filename
            path.write_bytes(image.data)
            exported.append(path)
        return exported

    def export_json(self, path: str | Path) -> Path:
        target = Path(path)
        images = [self.get(x.id, with_data=True) for x in self.list_images(sort="created_asc")]
        out: list[dict] = []
        for image in images:
            if image is None:
                continue
            hist = []
            for rev in self.history(image.id):
                data = self.revision_data(rev.id)
                hist.append({
                    "revision": rev.revision, "sha256": rev.sha256, "size": rev.size, "name": rev.name,
                    "createdAt": rev.created_at, "note": rev.note,
                    "dataBase64": base64.b64encode(data).decode("ascii") if data is not None else "",
                })
            out.append(image.to_dict(include_data=True, include_history=True, history=hist))
        payload = {"schema": "ddr5studio/spd-library-export/1.0", "exportedAt": _now(), "count": len(out), "images": out}
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def import_json(self, path: str | Path) -> int:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data.get("images", []) if isinstance(data, dict) else data
        added = 0
        for item in items:
            try:
                raw = item.get("dataBase64", "")
                blob = base64.b64decode(raw)
                meta = _analyze(blob)
                image = self.add(
                    blob, name=item.get("name") or None, description=item.get("description", ""),
                    tags=item.get("tags", []), notes=item.get("notes", ""), category=item.get("category", ""),
                    favorite=bool(item.get("favorite", False)), source_file=item.get("sourceFile", ""),
                    source_path=item.get("sourcePath", ""), change_note="Импорт JSON",
                )
                added += 1
            except Exception:
                continue
        return added
