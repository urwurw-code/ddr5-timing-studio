"""Обёртка над официальным ядром SPD-Reader-Writer (spdrwcore.dll, x86).

Все аппаратные операции (Arduino, RSWP) выполняет оригинальный проверенный
код 1a2m3/SPD-Reader-Writer через нашу маленькую x86-обёртку SpdRwBridge.exe.
Python только запускает её и разбирает строки ``TOKEN значение``.
"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


class UpstreamError(RuntimeError):
    """Ошибка аппаратного бэкенда SPD-Reader-Writer."""


@dataclass(frozen=True)
class BridgeInfo:
    port: str
    version: int | str
    rswp_support: int


@dataclass(frozen=True)
class BridgeDevice:
    address: int
    ram_type: str
    size: int
    is_ddr5: bool
    is_ddr4: bool
    probed: bool = True


@dataclass(frozen=True)
class BridgeWriteReport:
    changed_bytes: int
    pages_written: int
    bytes_written: int
    verified: bool


@dataclass(frozen=True)
class BridgeRswpStatus:
    mask: int
    bits: str
    support: int

    @property
    def blocks(self) -> list[bool]:
        return [c == "1" for c in self.bits.ljust(16, "0")[:16]]


def bridge_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assets" / "spdrw"


def bridge_path() -> Path:
    return bridge_dir() / "SpdRwBridge.exe"


class UpstreamBridge:
    def __init__(self, executable: str | Path | None = None, timeout: float = 120.0) -> None:
        self.executable = Path(executable) if executable is not None else bridge_path()
        self.timeout = float(timeout)

    def available(self) -> bool:
        return self.executable.is_file()

    def _run(self, args: list[str], timeout: float | None = None) -> tuple[int, list[str], dict[str, list[str]]]:
        if not self.available():
            raise UpstreamError(f"Не найден аппаратный мост SPD-Reader-Writer: {self.executable}")
        try:
            proc = subprocess.run(
                [str(self.executable), *args],
                capture_output=True,
                timeout=self.timeout if timeout is None else timeout,
                cwd=str(self.executable.parent),
            )
        except subprocess.TimeoutExpired as exc:
            raise UpstreamError("SPD-Reader-Writer не завершил операцию за отведённое время.") from exc
        except OSError as exc:
            raise UpstreamError(f"Не удалось запустить SPD-Reader-Writer: {exc}") from exc
        out = proc.stdout.decode("utf-8", "replace").splitlines()
        err = proc.stderr.decode("utf-8", "replace").strip()
        tokens: dict[str, list[str]] = {}
        for line in out:
            line = line.strip()
            if not line:
                continue
            key, _, value = line.partition(" ")
            tokens.setdefault(key.strip(), []).append(value.strip())
        if "ERROR" in tokens:
            raise UpstreamError("; ".join(tokens["ERROR"]))
        if proc.returncode not in (0, 2) and not tokens:
            raise UpstreamError(err[-500:] or f"Код возврата {proc.returncode}")
        return proc.returncode, out, tokens

    @staticmethod
    def _first(tokens: dict[str, list[str]], key: str, default: str = "") -> str:
        values = tokens.get(key)
        return values[0] if values else default

    @staticmethod
    def _int(tokens: dict[str, list[str]], key: str, default: int = 0) -> int:
        try:
            return int(UpstreamBridge._first(tokens, key, str(default)))
        except Exception:
            return default

    # ------------------------------------------------------------------ discovery / connection
    def find_arduino(self, timeout: float | None = None) -> list[str]:
        _rc, _out, tokens = self._run(["find"], timeout=timeout)
        return tokens.get("PORT", [])

    def info(self, port: str, baud: int = 115200) -> BridgeInfo:
        rc, _out, tokens = self._run(["info", port, str(int(baud))])
        if rc != 0 or self._first(tokens, "CONNECTED") != "1":
            raise UpstreamError("Arduino не ответил. Проверьте порт, прошивку SpdReaderWriter.ino и питание.")
        version_raw = self._first(tokens, "VERSION", "0")
        try:
            version: int | str = int(version_raw)
        except ValueError:
            version = version_raw
        return BridgeInfo(port=self._first(tokens, "PORT", port), version=version, rswp_support=self._int(tokens, "RSWP_SUPPORT"))

    def scan(self, port: str, baud: int = 115200) -> list[int]:
        rc, _out, tokens = self._run(["scan", port, str(int(baud))])
        if rc != 0:
            raise UpstreamError("SPD-Reader-Writer не смог просканировать шину.")
        return [int(x) for x in tokens.get("ADDR", [])]

    def identify(self, port: str, address: int, baud: int = 115200) -> BridgeDevice:
        rc, _out, tokens = self._run(["identify", port, str(int(address)), str(int(baud))])
        if rc != 0:
            raise UpstreamError("SPD-Reader-Writer не смог определить устройство по адресу.")
        ram_type = self._first(tokens, "RAMTYPE", "UNKNOWN")
        is_ddr5 = ram_type.upper() == "DDR5" or self._int(tokens, "DDR5") == 1
        is_ddr4 = ram_type.upper() in ("DDR4", "DDR4E", "LPDDR4", "LPDDR4X") or self._int(tokens, "DDR4") == 1
        return BridgeDevice(
            address=address,
            ram_type=ram_type,
            size=self._int(tokens, "SIZE"),
            is_ddr5=is_ddr5,
            is_ddr4=is_ddr4 and not is_ddr5,
        )

    # ------------------------------------------------------------------ read / write
    def read(self, port: str, address: int, destination: str | Path, baud: int = 115200) -> bytes:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination.unlink()
        rc, _out, tokens = self._run(["read", port, str(int(address)), str(destination), str(int(baud))])
        if rc != 0 or not destination.exists():
            raise UpstreamError("SPD-Reader-Writer не смог прочитать SPD.")
        data = destination.read_bytes()
        if not data:
            raise UpstreamError("SPD-Reader-Writer вернул пустой дамп.")
        return data

    def write(self, port: str, address: int, source: str | Path, baud: int = 115200) -> BridgeWriteReport:
        rc, _out, tokens = self._run(["write", port, str(int(address)), str(Path(source)), str(int(baud))])
        if "VERIFIED" not in tokens:
            raise UpstreamError("SPD-Reader-Writer не смог записать SPD (возможно, RSWP или обрыв связи).")
        report = BridgeWriteReport(
            changed_bytes=self._int(tokens, "CHANGED"),
            pages_written=self._int(tokens, "PAGES"),
            bytes_written=self._int(tokens, "WRITTEN"),
            verified=self._first(tokens, "VERIFIED") == "1",
        )
        if rc not in (0, 2):
            raise UpstreamError("SPD-Reader-Writer завершился с ошибкой записи.")
        return report

    # ------------------------------------------------------------------ RSWP
    def rswp_status(self, port: str, address: int, baud: int = 115200) -> BridgeRswpStatus:
        rc, _out, tokens = self._run(["rswp-status", port, str(int(address)), str(int(baud))])
        if rc != 0 or "RSWP_BITS" not in tokens:
            raise UpstreamError("SPD-Reader-Writer не смог прочитать статус RSWP.")
        return BridgeRswpStatus(
            mask=self._int(tokens, "RSWP_MASK"),
            bits=self._first(tokens, "RSWP_BITS", "0" * 16).zfill(16)[:16],
            support=self._int(tokens, "RSWP_SUPPORT"),
        )

    def rswp_set(self, port: str, address: int, block: int, baud: int = 115200) -> bool:
        rc, _out, tokens = self._run(["rswp-set", port, str(int(address)), str(int(block)), str(int(baud))])
        return self._first(tokens, "RESULT") == "1" and rc == 0

    def rswp_clear(self, port: str, address: int, baud: int = 115200) -> bool:
        rc, _out, tokens = self._run(["rswp-clear", port, str(int(address)), str(int(baud))])
        return self._first(tokens, "RESULT") == "1" and rc == 0

