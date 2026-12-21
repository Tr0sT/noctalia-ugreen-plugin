# SPDX-License-Identifier: GPL-3.0-only
import errno
import json
from pathlib import Path
import struct
import sys
import tomllib
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ugreen"))
import bridge
import ug3

STATUS = {
    1: bytes([1, 1, 100, 2, 1, 255, 3, 1, 255]), 2: bytes([0, 1, 8, 0, 0, 0]),
    4: bytes([0]), 5: bytes([3, 1, 9, 7, 1, 11, 15, 1, 8, 13, 1, 4, 14, 1, 3]),
    6: bytes([0]), 7: bytes([1, 1, 1, 2, 1, 8]), 8: bytes([0]), 14: bytes([0]),
    15: bytes([0]), 17: bytes([1]), 19: b"", 23: bytes([0]), 27: b"",
    29: bytes([1]), 31: bytes([4]),
}


class Headphones:
    """In-memory HP208 with split frames, notifications and configurable write errors."""

    def __init__(self):
        self.status = STATUS.copy()
        self.pending = b""
        self.key = None
        self.writes = []
        self.failure = None

    def settimeout(self, seconds):
        assert 0 < seconds <= 4

    def recv(self, size):
        n = min(size, 5)
        part, self.pending = self.pending[:n], self.pending[n:]
        return part

    def sendall(self, packet):
        magic, flags, seq, cmd, n = ug3.HEADER.unpack(packet[:6])
        raw = packet[6:-2]
        assert magic == 0xAA and n == len(raw) and packet[-2:] == ug3.crc(raw)
        if cmd == 255:
            assert self.key is None and flags == 0xB0
            first = ug3.fields(raw)[1]
            second = bytes(range(16))
            self.key = ug3.hashlib.sha256(ug3.SEED + first + second).digest()
            proof = ug3.crypt(self.key, first + second, encrypt=True)
            out = b"\0" + ug3.tlv(1, second) + ug3.tlv(2, proof)
        else:
            assert flags == 0xF0
            request = ug3.fields(ug3.crypt(self.key, raw, encrypt=False))
            if cmd == 1:
                assert len(request) <= 4 and all(v == b"\0" for v in request.values())
                reply = b"".join(ug3.tlv(t, self.status[t]) for t in request)
            else:
                self.writes.append((cmd, request))
                if self.failure == "lost_ack":
                    return
                if cmd == 6 and self.failure != "mismatch":
                    self.status[8] = request[1]
                elif cmd == 21:
                    self.status[27] = request[1]
                    self.status[4] = bytes([160])
                reply = b""
            out = ug3.crypt(self.key, b"\0" + reply, encrypt=True)
        self.pending += ug3.HEADER.pack(170, 0x30, 0, 0, 0) + b"\xff\xff"
        self.pending += ug3.HEADER.pack(170, flags | 2, seq, cmd, len(out)) + out
        self.pending += b"\0\0" if self.failure == "crc" else ug3.crc(out)


@patch("bridge.time.sleep", lambda _: None)
class TestBridge(unittest.TestCase):
    def setUp(self):
        self.device = Headphones()
        self.session = ug3.Session(self.device)

    def test_read_firmware_018(self):
        data = bridge.operate(self.session)
        self.assertEqual((data["firmware"], data["battery"], data["mode"]), ("0.1.8", 100, 0))
        self.assertEqual((data["level"], data["hd"], data["double"]), (4, 1, 11))
        self.assertNotIn("depth", data)
        self.assertNotIn("curve", data)
        self.assertEqual(data["bands"], bridge.BANDS)
        self.assertFalse(self.device.writes)

    def test_mode_readback(self):
        result = bridge.operate(self.session, ("mode", 0, 1))
        self.assertEqual(result["mode"], 1)
        self.assertEqual(self.device.writes, [(6, {1: b"\1"})])
        bridge.operate(self.session, ("mode", 1, 1))
        self.assertEqual(len(self.device.writes), 1)

    def test_curve_uses_current_bands(self):
        gains = [0, -6, 6, 1, 2, 3, 4, 5]
        prior = [bridge.BANDS, "empty", 0]
        result = bridge.operate(self.session, ("curve", prior, gains))
        self.assertEqual(result["eq"], 160)
        self.assertEqual(result["curve"], gains)
        cmd, payload = self.device.writes[0]
        self.assertEqual(cmd, 21)
        self.assertEqual(payload[1][:6], struct.pack(">HBHB", 62, 6, 250, 0))

    def test_reject_unsafe_edits(self):
        for change in (("mode", 1, 0), ("reset", None, 1), ("mode", 0, -1), ("eq", 0, 8),
                       ("game", 0, 1), ("multipoint", 0, 1), ("double", 11, 0),
                       ("curve", [bridge.BANDS, "empty", 0], [7]*8),
                       ("curve", [[200, 400], "empty", 0], [0, 0]), ("depth", None, 1)):
            with self.subTest(change=change), self.assertRaises(ug3.DeviceError):
                bridge.operate(self.session, change)
        self.assertFalse(self.device.writes)

    def test_writes_never_retry(self):
        for failure, message in [("lost_ack", "uncertain"), ("mismatch", "mismatch")]:
            device = Headphones()
            device.failure = failure
            with self.assertRaisesRegex(ug3.DeviceError, message):
                bridge.operate(ug3.Session(device), ("mode", 0, 1))
            self.assertEqual(len(device.writes), 1)

    def test_only_retry_busy_socket(self):
        old, fresh = Mock(), Mock()
        old.connect.side_effect = OSError(errno.EBUSY, "channel busy")
        with patch("bridge.socket.socket", side_effect=[old, fresh]):
            self.assertIs(bridge.connect("addr"), fresh)
            old.close.assert_called_once()
            fresh.connect.assert_called_once_with(("addr", 1))
        old.connect.side_effect = OSError(errno.ECONNREFUSED, "connection refused")
        with patch("bridge.socket.socket", side_effect=[old]), self.assertRaises(OSError):
            bridge.connect("addr")

    def test_bad_packet(self):
        self.assertEqual(ug3.crc(b"123456789"), b"\x29\xb1")
        self.device.failure = "crc"
        with self.assertRaisesRegex(ug3.DeviceError, "protocol"):
            bridge.operate(self.session)
        repeated = b"\1\1\2" * 2
        self.assertEqual(ug3.fields(repeated), {1: b"\2"})
        for raw in [b"\1", b"\1\2\3", repeated + b"\1\1\3"]:
            with self.assertRaises(ug3.DeviceError):
                ug3.fields(raw)
        with self.assertRaises(ug3.DeviceError):
            ug3.fields(repeated, unique=True)

    def test_match_exact_connected_model(self):
        def device(name):
            props = dict(Name=name, Address="01:23:45:67:89:AB", Connected=True, Paired=True)
            return {"org.bluez.Device1": {k: {"data": v} for k, v in props.items()}}
        objects = {"other": device("UGREEN Studio Pro")}
        self.assertFalse(bridge.connected(objects))
        objects["pair"] = device("UGREEN Studio Max5s")
        self.assertEqual(bridge.connected(objects), {"address": "01:23:45:67:89:AB"})
        objects["second"] = device("UGREEN HiTune Max5s")
        with self.assertRaisesRegex(ug3.DeviceError, "multiple"):
            bridge.connected(objects)
        with patch("bridge.host", return_value={"address": "01:23:45:67:89:AB"}):
            with self.assertRaisesRegex(ug3.DeviceError, "offline"):
                bridge.main(["disconnect", "22:22:22:22:22:22"])

    def test_catalog_and_locales(self):
        meta = tomllib.loads((ROOT / "catalog.toml").read_text())["plugin"][0]
        manifest = tomllib.loads((ROOT / "ugreen/plugin.toml").read_text())
        self.assertEqual(meta, {k: manifest[k] for k in meta})
        en, ru = [json.loads((ROOT / f"ugreen/translations/{lang}.json").read_text()) for lang in ("en", "ru")]
        self.assertEqual(en.keys(), ru.keys())
