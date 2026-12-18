"""CRC16/XMODEM (poly 0x1021, init 0), как в JEDEC DDR5 SPD, XMP 3.0 и EXPO."""
from __future__ import annotations


def crc16_xmodem(data: bytes | bytearray | memoryview) -> int:
    crc = 0
    for byte in data:
        crc ^= int(byte) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc & 0xFFFF


def get_u16le(data: bytes | bytearray | memoryview, offset: int) -> int:
    return int(data[offset]) | (int(data[offset + 1]) << 8)


def put_u16le(data: bytearray, offset: int, value: int) -> None:
    value = int(value) & 0xFFFF
    data[offset] = value & 0xFF
    data[offset + 1] = (value >> 8) & 0xFF


def get_u32le(data: bytes | bytearray | memoryview, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "little")


def put_u32le(data: bytearray, offset: int, value: int) -> None:
    data[offset : offset + 4] = int(value & 0xFFFFFFFF).to_bytes(4, "little")

