# SPDX-License-Identifier: GPL-3.0-only
"""JSON bridge for Noctalia. HP208 settings adapted from SoundCity/UgreenBackend.cs."""
import errno
import fcntl
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time

from ug3 import DeviceError, Session, fields, tlv

MODELS = {"UGREEN Studio Max5s", "UGREEN HiTune Max5s"}
BANDS = [62, 250, 500, 1000, 2000, 4000, 8000, 16000]
ANC_ACTIONS = (0, 9, 8, 16)
TRACK_ACTIONS = (0, 3, 4)
# Status tag, write opcode, payload tag, valid values.
SETTINGS = {
    "mode": (8, 6, 1, range(3)),
    "depth": (19, 6, 2, range(4)),
    "level": (31, 6, 3, range(5)),
    "eq": (4, 2, 1, range(8)),
    "game": (6, 5, 1, range(2)),
    "spatial": (14, 12, 1, range(2)),
    "wind": (23, 16, 1, range(2)),
    "multipoint": (15, 3, 1, range(2)),
    "hd": (17, 8, 1, range(2)),
    "limitPrompt": (29, 25, 1, range(2)),
    "language": (7, 9, 1, range(3)),
    "single": (5, 14, 3, ANC_ACTIONS),
    "double": (5, 14, 7, ANC_ACTIONS),
    "long": (5, 14, 15, ANC_ACTIONS),
    "plus": (5, 14, 13, TRACK_ACTIONS),
    "minus": (5, 14, 14, TRACK_ACTIONS),
}
TAGS = sorted({1, 2, 27, *(s[0] for s in SETTINGS.values())})


def run(*cmd):
    return subprocess.check_output(cmd, timeout=3, stderr=subprocess.DEVNULL)


def connected(objects):
    matches = []
    for interfaces in objects.values():
        dev = {k: v["data"] for k, v in interfaces.get("org.bluez.Device1", {}).items()}
        if dev.get("Name") not in MODELS or not dev.get("Connected") or not dev.get("Paired"):
            continue
        address = dev["Address"]
        if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
            continue
        info = {"address": address}
        battery = interfaces.get("org.bluez.Battery1", {}).get("Percentage", {}).get("data")
        if type(battery) is int and 0 <= battery <= 100:
            info["battery"] = battery
        matches.append(info)
    if len(matches) > 1:
        raise DeviceError("multiple")
    return matches[0] if matches else {}


def host():
    objects = json.loads(run("busctl", "--system", "--json=short", "call", "org.bluez", "/",
                             "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"))
    return connected(objects["data"][0])


def codec(address):
    try:
        for sink in json.loads(run("pactl", "-f", "json", "list", "sinks")):
            props = sink["properties"]
            if props.get("api.bluez5.address") == address:
                return props.get("api.bluez5.codec", "").upper()
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        pass
    return ""


def parse(raw):
    data = {}
    if len(raw.get(2, b"")) >= 3:
        data["firmware"] = ".".join(map(str, raw[2][:3]))
    nested = {t: fields(raw.get(t, b"")) for t in (1, 5, 7)}
    battery = nested[1].get(1, b"")
    if len(battery) == 1 and (battery[0] & 127) <= 100:
        data["battery"] = battery[0] & 127
    for name, (tag, _, sub, valid) in SETTINGS.items():
        value = nested[tag].get(sub, b"") if tag in nested else raw.get(tag, b"")
        if len(value) != 1:
            continue
        code = value[0]
        if code in valid or (name == "eq" and code == 160) or (tag == 5 and code == 11):
            data[name] = code
    if 27 in raw:
        curve = raw[27]
        if not curve:
            data["bands"] = BANDS
        elif len(curve) % 3 == 0 and 6 <= len(curve) <= 96:
            points = list(struct.iter_unpack(">HB", curve))
            hz = [f for f, _ in points]
            if (hz == sorted(set(hz)) and 20 <= hz[0] and hz[-1] <= 20000
                    and all(g <= 12 for _, g in points)):
                data["bands"] = hz
                data["curve"] = [g - 6 for _, g in points]
    if "firmware" not in data or "mode" not in data:
        raise DeviceError("protocol")
    return data


def encode(current, name, value):
    if name == "curve":
        bands = current.get("bands")
        if not bands or type(value) is not list or len(value) != len(bands):
            raise DeviceError("invalid")
        if not all(type(v) is int and -6 <= v <= 6 for v in value):
            raise DeviceError("invalid")
        return 21, tlv(1, b"".join(struct.pack(">HB", f, g + 6) for f, g in zip(bands, value)))
    if name not in SETTINGS or name not in current:
        raise DeviceError("invalid")
    _, cmd, sub, choices = SETTINGS[name]
    if type(value) is not int or value not in choices:
        raise DeviceError("invalid")
    if name in ("single", "double", "long", "plus", "minus") and current[name] == 11:
        raise DeviceError("invalid")  # Voice assistant has no confirmed write mapping.
    if value == 1 and ((name == "hd" and (current.get("multipoint") or current.get("game")))
                       or (name in ("game", "multipoint") and current.get("hd"))):
        raise DeviceError("incompatible")
    return cmd, tlv(sub, bytes([value]))


def observed(data, name):
    if name == "curve":
        return [data.get("bands"), data.get("curve", "empty"), data.get("eq", -1)]
    return data.get(name)


def operate(session, change=None):
    before = parse(session.read(TAGS))
    if change is None:
        return before
    name, expected, value = change
    if expected != observed(before, name):
        raise DeviceError("stale")
    cmd, payload = encode(before, name, value)
    if before.get(name) == value and (name != "curve" or before.get("eq") == 160):
        return before
    try:
        session.request(cmd, payload)
        time.sleep(1)
        after = parse(session.read(TAGS))
    except (DeviceError, OSError) as exc:
        # Never resend a write when the device may have already applied it.
        raise DeviceError("uncertain") from exc
    if after.get(name) != value or (name == "curve" and
            (after.get("eq") != 160 or after.get("bands") != before["bands"])):
        raise DeviceError("mismatch")
    return after


def connect(address):
    # BlueZ can still be releasing the previous RFCOMM channel after close.
    for delay in (0, 0.3, 0.65):
        if delay:
            time.sleep(delay)
        stream = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        try:
            stream.settimeout(4)
            stream.connect((address, 1))
            return stream
        except OSError as exc:
            stream.close()
            if exc.errno != errno.EBUSY:
                raise
    raise DeviceError("busy")


def main(args):
    device = host()
    if args == ["host"]:
        return device
    if len(args) < 2 or device.get("address") != args[1]:
        raise DeviceError("offline")
    action, address, *params = args
    if action == "set" and len(params) == 3:
        change = (params[0], json.loads(params[1]), json.loads(params[2]))
    elif action in ("read", "disconnect") and not params:
        change = None
    else:
        raise DeviceError("invalid")
    with open(os.path.join(os.environ["XDG_RUNTIME_DIR"], "noctalia-ugreen.lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DeviceError("busy") from exc
        if action == "disconnect":
            run("bluetoothctl", "disconnect", address)
            if host().get("address") == address:
                raise DeviceError("disconnect")
            return {"disconnected": True}
        with connect(address) as stream:
            status = operate(Session(stream), change)
    return {**device, **status, "codec": codec(address)}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:])))
    except DeviceError as exc:
        print(json.dumps({"error": str(exc)}))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        print(json.dumps({"error": "connection"}))
