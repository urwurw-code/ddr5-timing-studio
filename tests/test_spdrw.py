from __future__ import annotations

from pathlib import Path

import pytest

from ddr5studio.core.spdrw import UpstreamBridge, UpstreamError, bridge_path


def test_upstream_bridge_binaries_are_present_and_runnable():
    assert bridge_path().exists() and bridge_path().name == "SpdRwBridge.exe"
    d = bridge_path().parent
    for name in ("spdrwcore.dll", "CPUIDAPI.dll", "LICENSE-GPL-3.0.txt", "NOTICE.md"):
        assert (d / name).exists(), name
    bridge = UpstreamBridge()
    assert bridge.available()
    rc, out, tokens = bridge._run(["help"])
    assert rc == 0 and any("SpdRwBridge:" in line for line in out)
    assert "rswp-status" in "\n".join(out) and "rswp-set" in "\n".join(out)
    # Реальный Arduino.Find: без железа должен вернуть пустой список, а не упасть
    ports = bridge.find_arduino(timeout=60)
    assert isinstance(ports, list) and all(isinstance(p, str) for p in ports)
    with pytest.raises(UpstreamError, match="unknown command"):
        bridge._run(["no-such-command", "COM1"])


def test_upstream_bridge_parses_core_token_protocol(tmp_path):
    class StubBridge(UpstreamBridge):
        def __init__(self):
            super().__init__("unused")
            self.calls = []

        def _run(self, args, timeout=None):
            self.calls.append(list(args))
            cmd = args[0]
            if cmd == "find":
                return 0, [], {"COUNT": ["2"], "PORT": ["COM5", "COM9"]}
            if cmd == "info":
                return 0, [], {"CONNECTED": ["1"], "PORT": [args[1]], "VERSION": ["20231207"], "RSWP_SUPPORT": ["32"]}
            if cmd == "scan":
                return 0, [], {"COUNT": ["2"], "ADDR": ["80", "81"]}
            if cmd == "identify":
                return 0, [], {"ADDR": [args[2]], "RAMTYPE": ["DDR5"], "SIZE": ["1024"], "DDR5": ["1"], "DDR4": ["0"]}
            if cmd == "read":
                Path(args[3]).write_bytes(b"X" * 1024)
                return 0, [], {"READ": ["1024"], "FILE": [args[3]]}
            if cmd == "write":
                return 2, [], {"CHANGED": ["17"], "PAGES": ["2"], "WRITTEN": ["32"], "VERIFIED": ["0"]}
            if cmd == "rswp-status":
                return 0, [], {"RSWP_MASK": ["33"], "RSWP_BITS": ["1000010000000000"], "RSWP_SUPPORT": ["32"]}
            if cmd in ("rswp-set", "rswp-clear"):
                return 0, [], {"RESULT": ["1"]}
            return 1, [], {"ERROR": ["boom"]}

    stub = StubBridge()
    assert stub.find_arduino() == ["COM5", "COM9"]
    info = stub.info("COM5", 115200)
    assert info.version == 20231207 and info.rswp_support == 32 and stub.calls[-1] == ["info", "COM5", "115200"]
    assert stub.scan("COM5", 115200) == [80, 81]
    dev = stub.identify("COM5", 80, 115200)
    assert dev.is_ddr5 and dev.ram_type == "DDR5" and dev.size == 1024 and not dev.is_ddr4
    dest = tmp_path / "read.spd"
    data = stub.read("COM5", 80, dest, 115200)
    assert len(data) == 1024 and dest.read_bytes() == data
    report = stub.write("COM5", 80, dest, 115200)
    assert report.changed_bytes == 17 and report.pages_written == 2 and report.bytes_written == 32 and report.verified is False
    status = stub.rswp_status("COM5", 80, 115200)
    assert status.mask == 33 and status.blocks[0] is True and status.blocks[5] is True and sum(status.blocks) == 2
    assert stub.rswp_set("COM5", 80, 3, 115200) is True and stub.calls[-1] == ["rswp-set", "COM5", "80", "3", "115200"]
    assert stub.rswp_clear("COM5", 80, 115200) is True
