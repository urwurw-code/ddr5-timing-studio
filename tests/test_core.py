from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ddr5studio.core import (
    ALL_SLOTS,
    EXPO_SLOTS,
    MODE_PRESERVE_CYCLES,
    MODE_PRESERVE_NS,
    XMP_SLOTS,
    SlotConflictError,
    SlotError,
    SlotId,
    SlotUnavailableError,
    SpdFile,
    SpdFormatError,
    make_template_profile,
    plan_transfer,
    recalc_profile,
    transfer_profile,
)
from ddr5studio.core.constants import nominal_rate_from_tck, tck_from_rate
from ddr5studio.core.crc import crc16_xmodem, get_u16le, put_u16le
from ddr5studio.core.model import Profile, convert_profile, validate_profile
from ddr5studio.core.spd import KINGBANK_TRFC_NS, _ascii_name_bytes
from ddr5studio.core.timing import MODE_LABELS, preview_rate_ticks
from ddr5studio.core.units import (
    byte_to_voltage,
    cl_is_valid,
    cls_to_mask,
    effective_cl,
    encode_voltage_mv,
    mask_to_cls,
    shift_cl_mask,
    ticks_to_raw_unit,
    time_to_ticks,
    voltage_to_byte,
)

FIXTURES = Path(__file__).parent / "fixtures"
DEMO = Path(__file__).parents[1] / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"


def fixture(name: str = "xmp_expo.spd") -> SpdFile:
    return SpdFile.from_file(FIXTURES / name)


def demo() -> SpdFile:
    return SpdFile.from_file(DEMO)


def test_crc_reference_value():
    # CRC-16/XMODEM стандартный check для строки "123456789" = 0x31C3.
    assert crc16_xmodem(b"123456789") == 0x31C3


def test_parses_public_xmp_expo_fixture():
    d = fixture()
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    assert d.xmp_header_present and d.expo_present
    assert d.base_rate == 4800
    assert d.module_type == "UDIMM"
    keys = [p.slot.key for p in d.profiles]
    assert keys == ["xmp1", "xmp2", "expo1", "expo2"]
    x1 = d.get_profile(SlotId("xmp", 1))
    assert x1.name == "TG-6000-38-38-78"
    assert x1.data_rate == 6000 and x1.tck_ps == 333 and x1.cl_ticks == 38
    assert x1.supported_cls == [38]
    assert x1.vdd_mv == 1250 and x1.vddq_mv == 1250 and x1.vpp_mv == 1800 and x1.vmemctrl_mv == 1100
    e1 = d.get_profile(SlotId("expo", 1))
    assert e1.data_rate == 6000 and e1.cl_ticks == 38 and e1.vdd_mv == 1250
    assert e1.cl_mask == 0 and e1.command_rate == 0
    assert d.validate() == []


def test_xmp3_4_blocked_when_expo_present_and_xmp5_free():
    d = fixture()
    assert d.slot_status(SlotId("xmp", 3)) == "blocked"
    assert d.slot_status(SlotId("xmp", 4)) == "blocked"
    assert d.slot_status(SlotId("xmp", 5)) == "empty"
    assert d.get_profile(SlotId("xmp", 3)) is None
    assert all(s != SlotId("xmp", 3) for s in d.available_empty_slots())
    # без EXPO слоты 3/4 доступны
    d.delete_profile(SlotId("expo", 1))
    d.delete_profile(SlotId("expo", 2))
    assert not d.expo_present
    assert d.slot_status(SlotId("xmp", 3)) == "empty"
    assert d.slot_status(SlotId("xmp", 4)) == "empty"


def test_real_kingbank_like_demo_parses_and_validates():
    d = demo()
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    assert d.base_rate == 4800 and d.module_type == "UDIMM"
    keys = [p.slot.key for p in d.profiles]
    assert keys == ["xmp1", "expo1"]
    x = d.get_profile(SlotId("xmp", 1))
    assert x.name == "Lv1-6800C330" and x.data_rate == 6800
    assert x.cl_ticks == 34 and x.tck_ps == 294
    assert x.vdd_mv == 1400 and x.vddq_mv == 1400 and x.vpp_mv == 1800
    assert x.timings["tAA"] == 9984 and x.timings["tRCD"] == 13230
    assert x.timings["tRFC1"] == 295 and x.timings["tRFC2"] == 160 and x.timings["tRFCsb"] == 130
    # Частично заполненные вторичные тайминги (нули) допустимы.
    assert x.timings["tFAW"] == 0
    errors = [i for i in d.validate() if i.level == "error"]
    assert errors == []


def test_rejects_wrong_length_and_wrong_memory_type():
    with pytest.raises(SpdFormatError):
        SpdFile(b"\0" * 512)
    raw = bytearray(1024)
    raw[2] = 0x0B  # DDR4
    with pytest.raises(SpdFormatError):
        SpdFile(bytes(raw))
    raw[2] = 0x12
    assert len(SpdFile(bytes(raw)).data) == 1024


def test_noop_save_is_byte_exact(tmp_path):
    for name in ("xmp_expo.spd", "xmp_only.spd", "expo_xmp_hybrid.spd"):
        d = fixture(name)
        src = (FIXTURES / name).read_bytes()
        out = tmp_path / name
        saved, backup = d.save(out, make_backup=False)
        assert backup is None and saved.read_bytes() == src
        assert bytes(d.data) == src
        assert d.recalc_all_crcs() is None and bytes(d.data) == src


def test_save_backup_falls_back_to_portable_data_dir(tmp_path, monkeypatch):
    import ddr5studio.core.library as library_mod

    d = demo()
    out = tmp_path / "orig.spd"
    d.save(out, make_backup=False)
    portable_backup = tmp_path / "DDR5TimingStudio_Data" / "backups"
    monkeypatch.setattr(library_mod, "default_backup_dir", lambda: portable_backup)
    again = SpdFile.from_file(out)
    saved, backup = again.save(out, make_backup=True)
    assert backup is not None and backup.parent == portable_backup
    assert backup.read_bytes() == d.snapshot()
    assert saved.read_bytes() == again.data


def test_parse_demo_copy_is_anonymized():
    raw = bytearray(demo().data)
    assert raw[517:521] == b"\0\0\0\0"
    # Неизвестные/вендорские байты JEDEC-области не тронуты, кроме CRC/серийника.
    original = demo()
    assert original.base_crc_ok


def test_xmp_header_name_rename_and_enable_toggle():
    d = demo()
    slot = SlotId("xmp", 1)
    d.rename_profile(slot, "My DDR5 6400")
    assert d.get_profile(slot).name == "My DDR5 6400"
    assert d.xmp_header_crc_ok
    assert bytes(d.data[0x28E:0x29E]) == _ascii_name_bytes("My DDR5 6400")
    d.set_enabled(slot, False)
    assert not d.get_profile(slot).enabled
    assert not (d.xmp_enabled_bits & 1)
    assert d.xmp_header_crc_ok
    d.set_enabled(slot, True)
    assert d.get_profile(slot).enabled and d.xmp_header_crc_ok
    with pytest.raises(ValueError):
        d.rename_profile(slot, "Кириллица")
    with pytest.raises(ValueError):
        d.rename_profile(slot, "A" * 17)
    with pytest.raises(ValueError):
        d.rename_profile(slot, "   ")


def test_expo_enable_toggle_and_block_crc():
    d = fixture()
    slot = SlotId("expo", 2)
    before = bytes(d.data[0x340:0x3C0])
    d.set_enabled(slot, False)
    assert not d.get_profile(slot).enabled
    assert d.expo_crc_ok and d.get_profile(slot).crc_ok
    assert bytes(d.data[0x340:0x3C0]) != before
    d.set_enabled(slot, True)
    assert d.get_profile(slot).enabled and d.expo_crc_ok


def test_corrupt_crc_detection_and_visibility():
    d = demo()
    good = bytes(d.data)
    d.data[0x2C0 + 20] ^= 0xFF  # портим tRP в XMP1
    assert d.xmp_header_crc_ok  # заголовок не тронут
    assert not d.get_profile(SlotId("xmp", 1)).crc_ok
    assert any(i.code == "crc.invalid" for i in validate_profile(d.get_profile(SlotId("xmp", 1))))
    # EXPO: порча байта ломает CRC всего блока
    d.restore(good)
    d.data[0x350] ^= 0xFF
    assert not d.expo_crc_ok and not d.get_profile(SlotId("expo", 1)).crc_ok
    # запись профиля пересчитывает CRC и чинит
    p = d.get_profile(SlotId("xmp", 1)).clone()
    d.write_profile(SlotId("xmp", 1), p)
    assert d.xmp_header_crc_ok
    assert d.get_profile(SlotId("xmp", 1)).crc_ok


def test_recalc_all_crcs_repairs_recognized_profiles_without_touching_garbage(tmp_path):
    d = fixture("xmp_expo.spd")
    # только испорченное CRC профиля XMP1
    d.data[0x2C0 + 62] ^= 0xFF
    assert not d.get_profile(SlotId("xmp", 1)).crc_ok
    d.recalc_all_crcs()
    assert d.get_profile(SlotId("xmp", 1)).crc_ok
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    # испорченное CRC уже существующего профиля не мешает восстановить сумму
    p = d.get_profile(SlotId("xmp", 1)).clone()
    assert p.crc_ok
    # «мусор» в XMP5 из публичного примера не должен стать профилем после пересчёта
    assert d.get_profile(SlotId("xmp", 5)) is None
    garbage = bytes(d.data[0x3C0:0x400])
    d.recalc_all_crcs()
    assert bytes(d.data[0x3C0:0x400]) == garbage
    assert d.get_profile(SlotId("xmp", 5)) is None
    # save() также оставляет все распознанные суммы валидными
    d.data[0x2C0 + 62] ^= 0xFF
    out = tmp_path / "crc_check.spd"
    d.save(out, make_backup=False)
    again = SpdFile.from_file(out)
    assert again.base_crc_ok and again.xmp_header_crc_ok and again.expo_crc_ok
    assert again.get_profile(SlotId("xmp", 1)).crc_ok
    assert again.get_profile(SlotId("xmp", 2)).crc_ok
    assert again.get_profile(SlotId("xmp", 5)) is None


def test_zero_area_is_not_a_profile_and_garbage_in_xmp5_ignored():
    d = fixture()
    assert d.data[0x3C0:0x400] != bytes(64)  # в публичном примере там мусор
    assert d.get_profile(SlotId("xmp", 5)) is None
    d2 = fixture("xmp_only.spd")
    assert d2.get_profile(SlotId("xmp", 5)) is None
    assert [p.slot.key for p in d2.profiles] == ["xmp1"]


def test_conversion_xmp_to_expo_and_back_preserves_common_fields():
    d = demo()
    source = d.get_profile(SlotId("xmp", 1))
    e = convert_profile(source, SlotId("expo", 2))
    assert e.fmt == "expo" and e.slot == SlotId("expo", 2)
    for key in source.timings:
        assert e.timings[key] == source.timings[key]
    assert (e.vdd_mv, e.vddq_mv, e.vpp_mv) == (source.vdd_mv, source.vddq_mv, source.vpp_mv)
    assert e.cl_mask == 0 and e.command_rate == 0 and e.lowers == {}
    back = convert_profile(source, SlotId("xmp", 2))
    # same-format clone retains all settings
    assert back.fmt == "xmp" and back.timings == source.timings and back.name == source.name
    # EXPO -> XMP synthesizes mask and command rate
    x = convert_profile(d.get_profile(SlotId("expo", 1)), SlotId("xmp", 2))
    assert x.fmt == "xmp" and x.command_rate == 2
    assert x.cl_mask == cls_to_mask([34]) and x.cl_ticks == 34
    for key in d.get_profile(SlotId("expo", 1)).timings:
        assert x.timings[key] == d.get_profile(SlotId("expo", 1)).timings[key]
    assert not [i for i in validate_profile(x) if i.level == "error"]
    assert x.serialize()[62:64] == crc16_xmodem(x.serialize()[:62]).to_bytes(2, "little")


def test_recalc_preserve_ns_changes_effective_cl_not_raw_times():
    d = demo()
    p = d.get_profile(SlotId("xmp", 1))
    res = recalc_profile(p, 6400, MODE_PRESERVE_NS)
    q = res.profile
    assert res.changed and q.data_rate == 6400 and q.tck_ps == 312
    assert q.cl_ticks == 32 and q.required_cl == 32
    assert q.cl_mask == shift_cl_mask(p.cl_mask, -2)
    assert 20 in q.supported_cls and 22 in q.supported_cls and 24 in q.supported_cls
    assert 66 not in q.supported_cls
    assert q.cl_ticks < p.cl_ticks
    for key in p.timings:
        assert q.timings[key] == p.timings[key], key
    # сырьё не изменилось, поменялись tCK и маска CL
    assert p.timings["tAA"] == 9984 and q.timings["tAA"] == 9984
    assert not any(i.level == "error" for i in validate_profile(q))
    # вниз: 6800 -> 5600 CL должен вырасти
    down = recalc_profile(p, 5600, MODE_PRESERVE_NS).profile
    assert down.cl_ticks == 28 and down.tck_ps == 357
    # исходник не мутирован
    assert p.tck_ps == 294


def test_recalc_preserve_cycles_keeps_tick_counts_where_possible():
    d = demo()
    p = d.get_profile(SlotId("xmp", 1))
    res = recalc_profile(p, 6400, MODE_PRESERVE_CYCLES)
    q = res.profile
    assert q.data_rate == 6400 and q.cl_ticks == 34
    for key in ("tAA", "tRCD", "tRP", "tRAS", "tRC", "tWR", "tRRD_L"):
        assert q.ticks_for(key) == p.ticks_for(key), key
    for key in ("tRFC1", "tRFC2", "tRFCsb"):
        # целые нс: допускается отклонение не более 1 такта
        assert abs(q.ticks_for(key) - p.ticks_for(key)) <= 1, key
    assert q.time_ns("tAA") > p.time_ns("tAA")  # частота снижена → время выросло
    assert not any(i.level == "error" for i in validate_profile(q))
    up = recalc_profile(p, 7200, MODE_PRESERVE_CYCLES).profile
    assert up.cl_ticks == 34 and up.time_ns("tAA") < p.time_ns("tAA")
    for key in ("tAA", "tRCD", "tRP", "tRAS", "tRC", "tWR"):
        assert up.ticks_for(key) == p.ticks_for(key), key


def test_recalc_roundtrip_both_modes():
    d = demo()
    p = d.get_profile(SlotId("xmp", 1))
    mid = recalc_profile(p, 6400, MODE_PRESERVE_NS).profile
    back = recalc_profile(mid, 6800, MODE_PRESERVE_NS).profile
    assert back.tck_ps == p.tck_ps and back.timings == p.timings
    assert back.cl_ticks == p.cl_ticks
    assert back.supported_cls == p.supported_cls
    # preserve_cycles: обратный переход должен вернуть исходные ps-тайминги
    mid2 = recalc_profile(p, 6400, MODE_PRESERVE_CYCLES).profile
    back2 = recalc_profile(mid2, 6800, MODE_PRESERVE_CYCLES).profile
    for key in ("tAA", "tRCD", "tRP", "tRAS", "tRC", "tWR"):
        assert back2.ticks_for(key) == p.ticks_for(key), key
    assert back2.cl_ticks == p.cl_ticks


def test_recalc_expo_and_template_all_rates():
    d = demo()
    p = d.get_profile(SlotId("expo", 1))
    q = recalc_profile(p, 6000, MODE_PRESERVE_NS).profile
    assert q.data_rate == 6000 and q.cl_ticks == 30 and q.cl_mask == 0
    assert q.tck_ps == 333 and q.timings["tAA"] == p.timings["tAA"] == 9996
    # Шаблон для всех пресетов и обоих форматов проходит валидацию без ошибок.
    for fmt in ("xmp", "expo"):
        for rate in (4800, 5600, 6000, 6400, 6800, 7200, 8000, 9200):
            t = make_template_profile(fmt, rate, SlotId(fmt, 1))
            assert t.data_rate == rate
            errs = [i for i in validate_profile(t) if i.level == "error"]
            assert not errs, (fmt, rate, errs)
            assert t.tck_ps == tck_from_rate(rate)
            assert t.cl_ticks >= 20
            if fmt == "xmp":
                assert t.cl_mask and t.command_rate == 2 and t.name
                assert t.name.isascii() and len(t.name) <= 16
            else:
                assert t.cl_mask == 0 and t.name == ""


def test_recalc_invalid_rate_or_mode_rejected():
    p = demo().get_profile(SlotId("xmp", 1))
    with pytest.raises(ValueError):
        recalc_profile(p, 100, MODE_PRESERVE_NS)
    with pytest.raises(ValueError):
        recalc_profile(p, 6400, "bogus")


def test_doc_recalc_and_crc_are_valid(tmp_path):
    d = demo()
    slot = SlotId("xmp", 1)
    before_other = bytes(d.data[0x300:0x340])
    res = d.recalc_profile(slot, 6400, MODE_PRESERVE_NS)
    assert res.changed
    p = d.get_profile(slot)
    assert p.data_rate == 6400 and p.cl_ticks == 32 and p.crc_ok
    assert d.xmp_header_crc_ok and d.expo_crc_ok and d.base_crc_ok
    assert bytes(d.data[0x300:0x340]) == before_other  # соседний пустой слот не тронут
    out = tmp_path / "edited.spd"
    d.save(out, make_backup=False)
    again = SpdFile.from_file(out)
    assert again.get_profile(slot).cl_ticks == 32
    assert [i for i in again.validate() if i.level == "error"] == []


def test_base_timing_edit_and_rate_recalc():
    d = demo()
    before = d.base_timings()
    d.set_base_timing("tRCD", before["tRCD"] + 10)
    assert d.base_timings()["tRCD"] == before["tRCD"] + 10
    assert d.base_crc_ok
    with pytest.raises(ValueError):
        d.set_base_timing("tRCD", -1)
    raw_before = d.base_timings()
    tck = d.set_base_rate(5600, recalc=True, mode=MODE_PRESERVE_NS)
    assert tck == tck_from_rate(5600) and d.base_rate == 5600
    assert d.base_timings() == raw_before  # preserve_ns: сырьё не меняется
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    # preserve_cycles: такты tAA сохраняются
    d2 = demo()
    tck0 = d2.base_tck_ps
    taa0 = d2.base_timings()["tAA"]
    ticks0 = time_to_ticks(taa0, tck0)
    d2.set_base_rate(6400, recalc=True, mode=MODE_PRESERVE_CYCLES)
    assert time_to_ticks(d2.base_timings()["tAA"], d2.base_tck_ps) == ticks0
    assert d2.base_crc_ok
    # без пересчёта меняется только tCK
    d3 = demo()
    raw3 = d3.base_timings()
    d3.set_base_rate(6000, recalc=False)
    assert d3.base_timings() == raw3 and d3.base_crc_ok


def test_edit_serial_number_and_part_number_updates_base_crc_only(tmp_path):
    d = demo()
    before = bytes(d.data)
    old_serial = d.serial_number
    assert old_serial == "00000000"
    # серийный номер: 8 hex-цифр, старший байт первым, можно с 0x и в нижнем регистре
    canonical = d.set_serial_number("0x1a2b3c4d")
    assert canonical == "1A2B3C4D" and d.serial_number == "1A2B3C4D"
    assert bytes(d.data[517:521]) == bytes.fromhex("1A2B3C4D")
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    changed = {i for i, (a, b) in enumerate(zip(before, d.data)) if a != b}
    assert changed <= (set(range(517, 521)) | {510, 511})  # только серийник и CRC JEDEC
    assert get_u16le(d.data, 510) == crc16_xmodem(d.data[:510])  # CRC JEDEC пересчитан
    # Part Number: ASCII до 30 символов, дополняется нулями
    name = d.set_part_number("  DDR5 TEST 32G  ")
    assert name == "DDR5 TEST 32G" and d.part_number == "DDR5 TEST 32G"
    assert bytes(d.data[521:551]) == "DDR5 TEST 32G".encode("ascii").ljust(30, b"\0")
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    # XMP/EXPO-блоки и заголовок не затронуты, их CRC остались валидными
    assert bytes(d.data[0x280:]) == before[0x280:]
    # максимальная длина 30
    long_name = "A" * 30
    assert d.set_part_number(long_name) == long_name and d.part_number == long_name
    # пустое имя допустимо и очищает поле
    assert d.set_part_number("") == "" and d.part_number == "" and bytes(d.data[521:551]) == bytes(30)
    assert d.base_crc_ok
    # некорректные значения отклоняются, образ и CRC не меняются
    snap = d.snapshot()
    for bad in ("123", "123456789", "GGGGGGGG", "0x1234", "0104EEF6 "):
        if bad == "0104EEF6 ":
            continue  # пробелы по краям допустимы и обрезаются
        with pytest.raises(ValueError):
            d.set_serial_number(bad)
    with pytest.raises(ValueError):
        d.set_serial_number(123)
    for bad_part in ("A" * 31, "Кириллица", "bad\tname", "bad\nname"):
        with pytest.raises(ValueError):
            d.set_part_number(bad_part)
    assert d.snapshot() == snap
    # сохранение и повторное чтение сохраняют оба поля и валидный CRC
    d.set_serial_number("0104EEF6")
    d.set_part_number("MODULE-X 32GB")
    saved, _ = d.save(tmp_path / "identity.spd", make_backup=False)
    again = SpdFile.from_file(saved)
    assert again.serial_number == "0104EEF6" and again.part_number == "MODULE-X 32GB"
    assert again.base_crc_ok and again.xmp_header_crc_ok and again.expo_crc_ok
    assert again.get_profile(SlotId("xmp", 1)).timings == d.get_profile(SlotId("xmp", 1)).timings


def test_copy_profile_within_doc():
    d = demo()
    src_slot, dst_slot = SlotId("xmp", 1), SlotId("xmp", 2)
    src_before = d.get_profile(src_slot).clone()
    res = transfer_profile(d, src_slot, d, dst_slot, move=False)
    assert not res.moved and not res.converted and not res.source_cleared
    assert res.replaced_name is None and res.removed == []
    assert d.get_profile(src_slot).timings == src_before.timings
    dst = d.get_profile(dst_slot)
    assert dst is not None and dst.name == src_before.name and dst.enabled
    assert dst.timings == src_before.timings and dst.cl_ticks == src_before.cl_ticks
    assert d.xmp_header_crc_ok and dst.crc_ok
    assert d.xmp_enabled_bits & 0b11 == 0b11
    # повторное копирование в занятый слот заменяет, но не дублирует
    d.rename_profile(dst_slot, "Second")
    res2 = transfer_profile(d, src_slot, d, dst_slot, move=False)
    assert res2.replaced_name == "Second"
    assert d.get_profile(dst_slot).name == src_before.name
    assert [p.slot.key for p in d.profiles] == ["xmp1", "xmp2", "expo1"]


def test_move_profile_within_doc_and_same_slot_rejected():
    d = demo()
    src, dst = SlotId("xmp", 1), SlotId("xmp", 5)
    res = transfer_profile(d, src, d, dst, move=True)
    assert res.moved and res.source_cleared and d.get_profile(src) is None
    p = d.get_profile(dst)
    assert p is not None and p.cl_ticks == 34 and p.name == ""  # XMP5 не хранит имя
    assert d.get_profile(dst).timings["tAA"] == 9984
    assert not (d.xmp_enabled_bits & 1)
    assert d.xmp_header_crc_ok
    with pytest.raises(SlotError):
        transfer_profile(d, dst, d, dst, move=True)
    with pytest.raises(SlotError):
        transfer_profile(d, src, d, SlotId("xmp", 2), move=True)


def test_copy_xmp_to_expo_converts_and_source_remains():
    d = demo()
    src, dst = SlotId("xmp", 1), SlotId("expo", 2)
    x_original = d.get_profile(src).clone()
    res = transfer_profile(d, src, d, dst, move=False)
    assert res.converted and not res.moved and not res.source_cleared
    assert d.get_profile(src).timings == x_original.timings
    e = d.get_profile(dst)
    assert e is not None and e.fmt == "expo" and e.name == ""
    assert e.timings == x_original.timings and e.cl_mask == 0
    assert e.cl_ticks == x_original.cl_ticks
    assert (e.vdd_mv, e.vddq_mv, e.vpp_mv) == (x_original.vdd_mv, x_original.vddq_mv, x_original.vpp_mv)
    assert d.expo_crc_ok and d.expo_enabled_bits & 0b11 == 0b11
    assert not any(i.level == "error" for i in d.validate())


def test_move_xmp_to_expo_removes_source_and_converts():
    d = demo()
    src, dst = SlotId("xmp", 1), SlotId("expo", 2)
    res = transfer_profile(d, src, d, dst, move=True)
    assert res.moved and res.converted and res.source_cleared
    assert d.get_profile(src) is None
    assert d.get_profile(dst) is not None and d.get_profile(dst).cl_ticks == 34
    assert not (d.xmp_enabled_bits & 1)
    assert d.xmp_header_crc_ok and d.expo_crc_ok
    assert not any(i.level == "error" for i in d.validate())


def test_copy_expo_to_xmp_converts_and_generates_name_and_mask():
    d = fixture()
    src, dst = SlotId("expo", 1), SlotId("xmp", 5)
    res = transfer_profile(d, src, d, dst, move=False)
    assert res.converted and not res.moved
    x = d.get_profile(dst)
    assert x is not None and x.fmt == "xmp" and x.cl_mask == cls_to_mask([38])
    assert x.cl_ticks == 38 and x.command_rate == 2 and x.crc_ok
    assert x.name == ""  # пользовательский слот не хранит имя в заголовке
    assert d.xmp_header_crc_ok and d.expo_crc_ok
    # именованный слот получает сгенерированное ASCII-имя
    d2 = fixture()
    res2 = transfer_profile(d2, SlotId("expo", 1), d2, SlotId("xmp", 2), move=True)
    x2 = d2.get_profile(SlotId("xmp", 2))
    assert x2 is not None and x2.name and x2.name.isascii() and len(x2.name) <= 16
    assert x2.cl_mask == cls_to_mask([38]) and x2.command_rate == 2
    assert d2.get_profile(SlotId("expo", 1)) is None  # источник перенесён
    assert d2.get_profile(SlotId("expo", 2)) is not None  # EXPO2 ещё существует
    assert d2.expo_crc_ok and not any(i.level == "error" for i in d2.validate())


def test_expo_window_conflicts_and_auto_remove_xmp3_4():
    # Начинаем с xmp_only: добавляем XMP3 и XMP4, затем создаём EXPO.
    d = fixture("xmp_only.spd")
    d.write_profile(SlotId("xmp", 3), make_template_profile("xmp", 5600, SlotId("xmp", 3)))
    d.write_profile(SlotId("xmp", 4), make_template_profile("xmp", 6000, SlotId("xmp", 4)))
    assert [p.slot.key for p in d.profiles] == ["xmp1", "xmp3", "xmp4"]
    assert d.slot_status(SlotId("expo", 1)) == "empty"
    before = d.snapshot()
    with pytest.raises(SlotConflictError):
        d.write_profile(SlotId("expo", 1), make_template_profile("expo", 6000, SlotId("expo", 1)))
    assert d.snapshot() == before  # конфликт не меняет байты
    removed = d.write_profile(
        SlotId("expo", 1), make_template_profile("expo", 6000, SlotId("expo", 1)), allow_remove_conflicts=True
    )
    assert removed == [SlotId("xmp", 3), SlotId("xmp", 4)]
    keys = [p.slot.key for p in d.profiles]
    assert keys == ["xmp1", "expo1"]
    assert d.expo_crc_ok and d.xmp_header_crc_ok
    assert d.slot_status(SlotId("xmp", 3)) == "blocked"
    with pytest.raises(SlotUnavailableError):
        d.write_profile(SlotId("xmp", 3), make_template_profile("xmp", 5600, SlotId("xmp", 3)))
    assert not any(i.level == "error" for i in d.validate())


def test_move_xmp3_to_expo_replaces_conflicting_slots_and_removes_source():
    d = fixture("xmp_only.spd")
    d.write_profile(SlotId("xmp", 3), make_template_profile("xmp", 5600, SlotId("xmp", 3)))
    d.write_profile(SlotId("xmp", 4), make_template_profile("xmp", 6000, SlotId("xmp", 4)))
    res = transfer_profile(d, SlotId("xmp", 3), d, SlotId("expo", 1), move=True)
    assert res.converted and res.moved and res.source_cleared
    assert res.removed == ["XMP 3", "XMP 4"]
    keys = [p.slot.key for p in d.profiles]
    assert keys == ["xmp1", "expo1"]
    e = d.get_profile(SlotId("expo", 1))
    assert e.cl_ticks == make_template_profile("xmp", 5600, SlotId("xmp", 3)).cl_ticks
    assert d.expo_crc_ok and d.xmp_header_crc_ok


def test_moving_last_expo_frees_region_and_xmp3_usable():
    d = demo()
    # ещё один EXPO, чтобы переместить один из двух
    d.write_profile(SlotId("expo", 2), make_template_profile("expo", 6000, SlotId("expo", 2)))
    transfer_profile(d, SlotId("expo", 2), d, SlotId("xmp", 2), move=True)
    assert d.expo_present and d.get_profile(SlotId("expo", 1)) is not None
    # переносим последний EXPO1 в XMP5: блок EXPO должен исчезнуть
    res = transfer_profile(d, SlotId("expo", 1), d, SlotId("xmp", 5), move=True)
    assert res.moved and res.converted and res.source_cleared
    assert not d.expo_present
    assert bytes(d.data[0x340:0x3C0]) == bytes(0x80)
    assert d.slot_status(SlotId("xmp", 3)) == "empty"
    # после освобождения можно создать XMP3 и записать EXPO обратно с предупреждением
    d.write_profile(SlotId("xmp", 3), make_template_profile("xmp", 5600, SlotId("xmp", 3)))
    assert d.get_profile(SlotId("xmp", 3)) is not None
    with pytest.raises(SlotConflictError):
        d.write_profile(SlotId("expo", 1), make_template_profile("expo", 6000, SlotId("expo", 1)))
    assert not any(i.level == "error" for i in d.validate())


def test_cross_document_transfer_and_source_cleanup():
    a = demo()
    b = fixture("xmp_only.spd")  # без EXPO: можно использовать XMP3
    # перенос XMP1 из A в B, XMP3
    res = transfer_profile(a, SlotId("xmp", 1), b, SlotId("xmp", 3), move=True)
    assert res.moved and not res.converted and res.dest_path == b.path
    assert a.get_profile(SlotId("xmp", 1)) is None and a.get_profile(SlotId("expo", 1)) is not None
    x = b.get_profile(SlotId("xmp", 3))
    assert x is not None and x.name == "Lv1-6800C330" and x.cl_ticks == 34 and x.crc_ok
    assert b.xmp_header_crc_ok and a.xmp_header_crc_ok
    # перенос EXPO1 из A в B (EXPO ещё нет, XMP3 занят → конфликт и удаление XMP3)
    res2 = transfer_profile(a, SlotId("expo", 1), b, SlotId("expo", 1), move=True)
    assert not res2.converted and res2.moved and res2.removed == ["XMP 3"]
    assert not a.expo_present and a.profiles == []
    assert b.get_profile(SlotId("expo", 1)) is not None
    assert b.get_profile(SlotId("xmp", 3)) is None
    assert b.expo_crc_ok and not any(i.level == "error" for i in b.validate())


def test_transfer_is_transactional_on_failure(monkeypatch):
    a = demo()
    b = fixture("xmp_only.spd")
    before_a, before_b = a.snapshot(), b.snapshot()

    def boom(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(b, "write_profile", boom)
    with pytest.raises(RuntimeError):
        transfer_profile(a, SlotId("xmp", 1), b, SlotId("xmp", 2), move=True)
    assert a.snapshot() == before_a and b.snapshot() == before_b


def test_plan_transfer_reports_conversion_warnings_and_no_mutation():
    d = demo()
    before = d.snapshot()
    plan = plan_transfer(d, SlotId("xmp", 1), d, SlotId("expo", 2), move=False)
    assert plan.converted and not plan.move and plan.replaced_name is None
    assert any("Конвертация XMP → EXPO" in w for w in plan.warnings)
    assert d.snapshot() == before
    plan2 = plan_transfer(d, SlotId("xmp", 1), d, SlotId("xmp", 2), move=True)
    assert not plan2.converted and plan2.move and not plan2.removed
    with pytest.raises(SlotError):
        plan_transfer(d, SlotId("xmp", 1), d, SlotId("xmp", 1))
    with pytest.raises(SlotUnavailableError):
        plan_transfer(d, SlotId("xmp", 1), d, SlotId("xmp", 3))


def test_profile_json_roundtrip():
    p = demo().get_profile(SlotId("xmp", 1))
    data = p.to_dict()
    assert data["timingsRaw"] == p.timings and data["clTicks"] == p.cl_ticks
    q = Profile.from_dict(json.loads(json.dumps(data)))
    assert q.fmt == p.fmt and q.slot == p.slot and q.name == p.name
    assert q.timings == p.timings and q.cl_mask == p.cl_mask and q.command_rate == p.command_rate
    assert q.vdd_mv == p.vdd_mv and q.lowers == p.lowers and q.tck_ps == p.tck_ps
    assert q.cl_ticks == p.cl_ticks
    assert q.serialize() == p.serialize()
    # EXPO
    e = demo().get_profile(SlotId("expo", 1))
    e2 = Profile.from_dict(json.loads(json.dumps(e.to_dict())))
    assert e2.fmt == "expo" and e2.timings == e.timings and e2.serialize() == e.serialize()


def test_unknown_block_bytes_survive_edit_copy_and_recalc():
    d = demo()
    slot = SlotId("xmp", 1)
    p = d.get_profile(slot).clone()
    raw = bytearray(p.raw_block)
    raw[3] = 0x5A
    raw[12] = 0x7E
    raw[55] = 0xA5
    raw[58] = 0x3C
    p.raw_block = bytes(raw)
    d.write_profile(slot, p)
    edited = d.get_profile(slot)
    assert edited.raw_block[3] == 0x5A and edited.raw_block[12] == 0x7E
    assert edited.raw_block[55] == 0xA5 and edited.raw_block[58] == 0x3C
    assert edited.crc_ok and d.xmp_header_crc_ok
    # пересчёт частоты не затирает неописанные байты
    r = recalc_profile(edited, 6400, MODE_PRESERVE_NS)
    assert r.profile.raw_block[3] == 0x5A and r.profile.raw_block[12] == 0x7E
    assert r.profile.raw_block[55] == 0xA5 and r.profile.raw_block[58] == 0x3C
    d.write_profile(slot, r.profile)
    after = d.get_profile(slot)
    assert after.raw_block[55] == 0xA5 and after.crc_ok and after.cl_ticks == 32
    # копирование в другой слот того же формата сохраняет блок полностью
    d2 = demo()
    p2 = d2.get_profile(slot).clone()
    raw2 = bytearray(p2.raw_block)
    raw2[12] = 0x7E
    raw2[58] = 0x3C
    p2.raw_block = bytes(raw2)
    d2.write_profile(slot, p2)
    transfer_profile(d2, slot, d2, SlotId("xmp", 2), move=False)
    copied = d2.get_profile(SlotId("xmp", 2))
    assert copied.raw_block[12] == 0x7E and copied.raw_block[58] == 0x3C
    assert copied.raw_block[:62] == d2.get_profile(slot).raw_block[:62]
    assert copied.crc_ok


def test_units_rounding_voltage_and_cl_helpers():
    assert time_to_ticks(9984, 294) == 34
    assert time_to_ticks(0, 300) == 0
    for tck in (294, 312, 333, 416, 250, 357):
        for ticks in (20, 30, 32, 34, 38, 48, 96, 150, 543, 1001):
            raw = ticks_to_raw_unit(ticks, tck, "ps")
            assert time_to_ticks(raw, tck) == ticks, (tck, ticks, raw)
            ns = ticks_to_raw_unit(ticks, tck, "ns")
            assert abs(time_to_ticks(ns * 1000, tck) - ticks) <= 3, (tck, ticks, ns)
    assert byte_to_voltage(0x25) == 1250 and byte_to_voltage(0x30) == 1800 and byte_to_voltage(0x22) == 1100
    for mv in (1100, 1250, 1300, 1350, 1400, 1500, 1800):
        assert byte_to_voltage(voltage_to_byte(mv)) == mv
    assert encode_voltage_mv(1333) == 1350 and encode_voltage_mv(1349) in (1350, 1350)
    assert mask_to_cls(cls_to_mask([30, 32, 34])) == [30, 32, 34]
    assert shift_cl_mask(cls_to_mask([30, 32, 34]), 2) == cls_to_mask([32, 34, 36])
    assert shift_cl_mask(cls_to_mask([30, 98]), 2) == cls_to_mask([32])
    assert cl_is_valid(30) and not cl_is_valid(31) and not cl_is_valid(100)
    assert effective_cl(9984, 294, cls_to_mask([20, 22, 30, 34, 36])) == (34, 34)
    assert effective_cl(9984, 294, cls_to_mask([22, 24])) == (34, 34)
    assert nominal_rate_from_tck(294) == 6800 and nominal_rate_from_tck(312) == 6400
    for r in (4800, 5600, 6000, 6400, 6800, 7200, 8000):
        assert nominal_rate_from_tck(tck_from_rate(r)) == r


def test_kingbank_agesa_analysis_detects_24gb_nonbinary_trfc_problem():
    d = demo()
    assert d.density_gb == 24
    a = d.analyze_kingbank_agesa()
    assert a.density_gb == 24 and a.is_non_binary and a.affected
    assert len(a.changes) == 9  # 3 JEDEC SLR + 3 XMP1 + 3 EXPO1
    assert a.profile_scopes == ["JEDEC", "XMP 1", "EXPO 1"]
    for ch in a.changes:
        timing_key = ch.field.split("_")[0] if ch.slot_key is None else ch.field
        assert ch.old_ns < ch.new_ns == KINGBANK_TRFC_NS[timing_key]
    base = {(c.field, c.old_ns, c.new_ns) for c in a.changes if c.slot_key is None}
    assert base == {
        ("tRFC1_slr", 295, 410),
        ("tRFC2_slr", 160, 220),
        ("tRFCsb_slr", 130, 190),
    }
    xmp = {(c.field, c.old_ns, c.new_ns) for c in a.changes if c.scope == "XMP 1"}
    assert xmp == {("tRFC1", 295, 410), ("tRFC2", 160, 220), ("tRFCsb", 130, 190)}
    expo = {(c.field, c.old_ns, c.new_ns) for c in a.changes if c.scope == "EXPO 1"}
    assert expo == xmp
    assert "9 значений" in a.summary() and "410/220/190" in a.summary()


def test_kingbank_agesa_fix_updates_jedec_and_all_profiles_and_crc(tmp_path):
    from ddr5studio.core import SpdFile as S
    d = demo()
    before_base = d.base_timings()
    x = d.get_profile(SlotId("xmp", 1)).clone()
    e = d.get_profile(SlotId("expo", 1)).clone()
    extra = make_template_profile("xmp", 6000, SlotId("xmp", 2))
    extra.timings["tRFC1"] = 295
    extra.timings["tRFC2"] = 160
    extra.timings["tRFCsb"] = 130
    d.write_profile(SlotId("xmp", 2), extra)
    a = d.analyze_kingbank_agesa()
    assert any(c.scope == "XMP 2" for c in a.changes)
    res = d.fix_kingbank_agesa()
    assert res.applied and res.is_non_binary and res.density_gb == 24
    assert len(res.changes) == 12 and "410/220/190" in res.message
    base_after = d.base_timings()
    assert base_after["tRFC1_slr"] == 410 and base_after["tRFC2_slr"] == 220 and base_after["tRFCsb_slr"] == 190
    assert base_after["tRFC1_dlr"] == 0 and base_after["tRFC2_dlr"] == 0 and base_after["tRFCsb_dlr"] == 0
    # Остальные JEDEC-тайминги не изменились
    for k, v in before_base.items():
        if "RFC" not in k:
            assert base_after[k] == v
    for slot, original in ((SlotId("xmp", 1), x), (SlotId("expo", 1), e)):
        p = d.get_profile(slot)
        assert p.timings["tRFC1"] == 410 and p.timings["tRFC2"] == 220 and p.timings["tRFCsb"] == 190
        for k, v in original.timings.items():
            if not k.startswith("tRFC"):
                assert p.timings[k] == v, (slot, k)
        assert p.name == original.name and p.tck_ps == original.tck_ps
        assert (p.vdd_mv, p.vddq_mv, p.vpp_mv) == (original.vdd_mv, original.vddq_mv, original.vpp_mv)
        assert p.crc_ok and p.cl_ticks == original.cl_ticks and p.cl_mask == original.cl_mask
    p2 = d.get_profile(SlotId("xmp", 2))
    assert p2.timings["tRFC1"] == 410 and p2.timings["tRFC2"] == 220 and p2.timings["tRFCsb"] == 190
    assert d.base_crc_ok and d.xmp_header_crc_ok and d.expo_crc_ok
    assert not d.analyze_kingbank_agesa().affected
    assert d.fix_kingbank_agesa().applied is False
    # Пустой EXPO2 больше не «включён» после перезаписи заголовка EXPO.
    assert d.expo_enabled_bits & 0x02 == 0
    out = tmp_path / "kingbank_fixed.spd"
    d.save(out, make_backup=False)
    again = S.from_file(out)
    assert again.base_crc_ok and again.xmp_header_crc_ok and again.expo_crc_ok
    assert again.get_profile(SlotId("xmp", 1)).timings["tRFC1"] == 410
    assert again.get_profile(SlotId("expo", 1)).timings["tRFCsb"] == 190
    assert [i for i in again.validate() if i.level == "error"] == []


def test_kingbank_agesa_fix_skips_16gb_and_high_custom_values_and_48gb_is_detected():
    # 16-Гбит модуль не относится к «non-binary» проблеме.
    f16 = fixture()
    assert f16.density_gb == 16
    a16 = f16.analyze_kingbank_agesa()
    assert not a16.is_non_binary and not a16.affected and a16.changes == []
    before = f16.snapshot()
    res16 = f16.fix_kingbank_agesa()
    assert not res16.applied and f16.snapshot() == before
    # 48-Гбит (код 7) определяется как non-binary; 295/160/130 исправляются.
    d48 = demo()
    d48.data[4] = (d48.data[4] & 0xF0) | 7
    d48._update_base_crc()
    assert d48.density_gb == 48 and d48.analyze_kingbank_agesa().affected
    assert d48.fix_kingbank_agesa().applied
    assert d48.get_profile(SlotId("xmp", 1)).timings["tRFC1"] == 410
    # Пользовательские значения выше рекомендуемых не занижаются.
    d = demo()
    p = d.get_profile(SlotId("xmp", 1))
    p.timings["tRFC1"] = 500
    p.timings["tRFC2"] = 100
    p.timings["tRFCsb"] = 200
    d.write_profile(SlotId("xmp", 1), p)
    a = d.analyze_kingbank_agesa()
    xmp_changes = {(c.field, c.old_ns, c.new_ns) for c in a.changes if c.scope == "XMP 1"}
    assert xmp_changes == {("tRFC2", 100, 220)}
    d.fix_kingbank_agesa()
    fixed = d.get_profile(SlotId("xmp", 1))
    assert (fixed.timings["tRFC1"], fixed.timings["tRFC2"], fixed.timings["tRFCsb"]) == (500, 220, 200)
    # Если все значения уже в норме — изменений нет.
    d2 = demo()
    d2.fix_kingbank_agesa()
    assert not d2.analyze_kingbank_agesa().affected
    snap = d2.snapshot()
    res = d2.fix_kingbank_agesa()
    assert not res.applied and d2.snapshot() == snap


def test_kingbank_agesa_fix_is_atomic():
    d = demo()
    before = d.snapshot()

    def boom(*args, **kwargs):
        raise RuntimeError("write failure")

    d.write_profile = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        d.fix_kingbank_agesa()
    assert d.snapshot() == before
