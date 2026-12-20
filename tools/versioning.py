"""Автонумерация версий DDR5 Timing Studio: 2.2 → 2.3 → 2.4 → … (до 3.0 вручную).

Использование:
    python tools/versioning.py current
    python tools/versioning.py prepare      # синхронизировать __version__ и version_info
    python tools/versioning.py bump-minor   # 2.3 → 2.4 (ручной инкремент)
    python tools/versioning.py begin-build  # учесть прошлую сборку; вернуть версию для новой
    python tools/versioning.py finish-build # запомнить успешно собранную версию
    python tools/versioning.py set 3.0      # только вручную, когда пользователь скажет «версия 3»

Политика: версия состоит из двух чисел major.minor, без patch. Текущая версия
хранится в VERSION. Первая сборка после установки VERSION использует её как
есть. Каждая следующая успешная сборка автоматически увеличивает minor:
2.3 → 2.4 → 2.5 → … Автоинкремент никогда не переходит на major=3 сам —
это делается только явной командой set, когда пользователь разрешит версию 3.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
INIT_FILE = ROOT / "src" / "ddr5studio" / "__init__.py"
STATE_FILE = ROOT / "tools" / "version_state.json"
VERSION_INFO = ROOT / "tools" / "version_info.txt"
PYPROJECT = ROOT / "pyproject.toml"


def parse(version: str) -> tuple[int, int]:
    """Разобрать версию вида major.minor (2.3, 2.4, …, 10.12)."""
    m = re.fullmatch(r"(\d+)\.(\d+)", version.strip())
    if not m:
        raise ValueError(f"Ожидается версия вида X.Y (например, 2.3): {version!r}")
    return int(m.group(1)), int(m.group(2))


def current() -> str:
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def _write_version(version: str) -> None:
    parse(version)
    VERSION_FILE.write_text(version + "\n", encoding="utf-8")
    text = INIT_FILE.read_text(encoding="utf-8")
    text2, n = re.subn(r'^__version__ = "[^"]+"', f'__version__ = "{version}"', text, count=1, flags=re.M)
    if n != 1:
        raise RuntimeError("Не найдена строка __version__ в __init__.py")
    INIT_FILE.write_text(text2, encoding="utf-8")
    _sync_metadata(version)


def _sync_metadata(version: str) -> None:
    major, minor = parse(version)
    info = VERSION_INFO
    if not info.exists():
        return
    text = info.read_text(encoding="utf-8")
    text = re.sub(r"filevers=\(\d+, \d+, \d+, \d+\)", f"filevers=({major}, {minor}, 0, 0)", text)
    text = re.sub(r"prodvers=\(\d+, \d+, \d+, \d+\)", f"prodvers=({major}, {minor}, 0, 0)", text)
    text = re.sub(r"StringStruct\('FileVersion', '[^']+'\)", f"StringStruct('FileVersion', '{version}')", text)
    text = re.sub(r"StringStruct\('ProductVersion', '[^']+'\)", f"StringStruct('ProductVersion', '{version}')", text)
    info.write_text(text, encoding="utf-8")
    if PYPROJECT.exists():
        text = PYPROJECT.read_text(encoding="utf-8")
        text2, n = re.subn(r'^version = "[^"]+"', f'version = "{version}"', text, count=1, flags=re.M)
        if n == 1:
            PYPROJECT.write_text(text2, encoding="utf-8")


def _read_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def bump_minor() -> str:
    """Увеличить minor: 2.3 → 2.4. Major=3 автоматически не наступает."""
    major, minor = parse(current())
    version = f"{major}.{minor + 1}"
    _write_version(version)
    return version


def begin_build() -> str:
    """Вернуть версию новой сборки; если она уже собиралась — увеличить minor."""
    version = current()
    state = _read_state()
    if state.get("last_built") == version:
        version = bump_minor()
    _sync_metadata(version)
    state["pending"] = version
    _write_state(state)
    print(version)
    return version


def finish_build(version: str | None = None) -> str:
    version = version or current()
    state = _read_state()
    state["last_built"] = version
    state.pop("pending", None)
    _write_state(state)
    print(version)
    return version


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "current"
    if cmd == "current":
        print(current())
    elif cmd == "prepare":
        v = current()
        _write_version(v)
        print(v)
    elif cmd == "bump-minor":
        print(bump_minor())
    elif cmd == "begin-build":
        begin_build()
    elif cmd == "finish-build":
        finish_build(argv[1] if len(argv) > 1 else None)
    elif cmd == "set":
        _write_version(argv[1])
        print(current())
    else:
        raise SystemExit(f"Неизвестная команда: {cmd}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
