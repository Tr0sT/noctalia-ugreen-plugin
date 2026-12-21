# SPDX-License-Identifier: GPL-3.0-only
"""HP208 UG3 transport. Adapted from GoblinRules/SoundCity, UgreenTransport.cs."""
import binascii
import hashlib
import hmac
import os
import struct
import time

# Public UG3 protocol constant used by both ends of the handshake.
SEED = bytes([117, 71, 29, 88, 250, 79, 30, 228, 178, 69, 175, 64, 160, 231, 205, 99])
HEADER = struct.Struct(">BBBBH")


class DeviceError(Exception):
    """A message key for the Noctalia UI."""


def tlv(tag, data):
    return bytes([tag, len(data)]) + data


def fields(data, *, unique=False):
    result = {}
    while data:
        if len(data) < 2:
            raise DeviceError("protocol")
        tag, size = data[:2]
        if len(data) < size + 2:
            raise DeviceError("protocol")
        value, data = data[2:2 + size], data[2 + size:]
        if tag in result and (unique or result[tag] != value):
            raise DeviceError("conflict")
        result[tag] = value
    return result


def crypt(key, data, *, encrypt):
    # Keep the BlueZ-only bar refresh independent of crypto initialization.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    aes = Cipher(algorithms.AES(key), modes.CBC(key[16:]))
    if encrypt:
        pad = PKCS7(128).padder()
        ctx = aes.encryptor()
        return ctx.update(pad.update(data) + pad.finalize()) + ctx.finalize()
    ctx = aes.decryptor()
    pad = PKCS7(128).unpadder()
    try:
        return pad.update(ctx.update(data) + ctx.finalize()) + pad.finalize()
    except ValueError as exc:
        raise DeviceError("protocol") from exc


def crc(data):
    return binascii.crc_hqx(data, 0xFFFF).to_bytes(2, "big")


class Session:
    def __init__(self, stream):
        self.stream = stream
        self.sequence = 0
        self.key = None
        first = os.urandom(16)
        reply = fields(self.request(255, tlv(1, first) + tlv(2, b"")), unique=True)
        second = reply.get(1, b"")
        if len(second) != 16 or len(reply.get(2, b"")) != 48:
            raise DeviceError("handshake")
        key = hashlib.sha256(SEED + first + second).digest()
        if not hmac.compare_digest(crypt(key, reply[2], encrypt=False), first + second):
            raise DeviceError("handshake")
        self.key = key

    def _read(self, size, deadline):
        buf = bytearray()
        while len(buf) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.stream.settimeout(remaining)
            part = self.stream.recv(size - len(buf))
            if not part:
                raise DeviceError("closed")
            buf.extend(part)
        return bytes(buf)

    def request(self, cmd, payload):
        self.sequence += 1
        data = crypt(self.key, payload, encrypt=True) if self.key else payload
        if len(data) > 240:
            raise DeviceError("invalid")
        header = HEADER.pack(0xAA, 0xF0 if self.key else 0xB0, self.sequence, cmd, len(data))
        deadline = time.monotonic() + 4
        self.stream.settimeout(4)
        self.stream.sendall(header + data + crc(data))
        for _ in range(12):
            magic, flags, seq, opcode, size = HEADER.unpack(self._read(6, deadline))
            if magic != 0xAA or size > 4096:
                raise DeviceError("protocol")
            raw = self._read(size, deadline)
            if self._read(2, deadline) != crc(raw):
                raise DeviceError("protocol")
            if seq != self.sequence or cmd != opcode or flags & 6 != 2:
                continue  # Unsolicited notifications are not acknowledgements.
            if flags & 8 or bool(flags & 64) != bool(self.key):
                raise DeviceError("protocol")
            reply = crypt(self.key, raw, encrypt=False) if self.key else raw
            if reply[:1] != b"\0":
                raise DeviceError("rejected")
            return reply[1:]
        raise DeviceError("protocol")

    def read(self, tags):
        result = {}
        # The HP208 can return at most one frame of settings at a time.
        for start in range(0, len(tags), 4):
            group = tags[start:start + 4]
            values = fields(self.request(1, b"".join(tlv(tag, b"\0") for tag in group)))
            result.update((t, values[t]) for t in group if t in values)
        return result
