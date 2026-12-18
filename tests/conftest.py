from __future__ import annotations

import shutil
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture
def tmp_path():
    """Рабочий tmp в каталоге проекта (не зависит от ACL системного TEMP)."""
    base = ROOT / "tests" / ".tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / uuid.uuid4().hex
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
    from ddr5studio.app import create_application

    app = create_application(["pytest"])
    yield app


@pytest.fixture
def window(tmp_path, qapp):
    from ddr5studio.gui.main_window import MainWindow

    win = MainWindow(data_dir=tmp_path / "runtime")
    win.show()
    qapp.processEvents()
    yield win
    for doc in win.docs:
        doc.saved_snapshot = doc.file.snapshot()
    win.close()
    qapp.processEvents()

