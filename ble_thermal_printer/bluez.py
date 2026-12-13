"""BlueZ (Linux) workarounds for printers that advertise as dual-mode.

The printer's LE advertisement does not set the "BR/EDR not supported" flag, so
BlueZ treats it as a dual-mode device and Device1.Connect() picks Bluetooth
Classic. That fails with org.bluez.Error.BREDR.ProfileUnavailable ("No more
profiles to connect to"). Two ways to get an LE connection instead:

1. Set Device1.PreferredBearer to "le" (newer BlueZ; experimental property).
2. Remove the device and call Adapter1.ConnectDevice() with an LE AddressType,
   which connects over LE. Bleak then sees the device as already connected and
   skips its own Connect() call.

Everything here is best effort: failures are logged, never raised, except from
connect_le(), whose error replaces the original one.
"""
from __future__ import annotations

import asyncio
import logging
import sys

from bleak.backends.device import BLEDevice

log = logging.getLogger("ble_thermal_printer")

BLUEZ = "org.bluez"
BREDR_ERRORS = ("org.bluez.Error.BREDR.ProfileUnavailable",)


def available() -> bool:
    return sys.platform.startswith("linux")


def device_path(dev: BLEDevice) -> str | None:
    details = dev.details if isinstance(dev.details, dict) else {}
    return details.get("path")


def address_type(dev: BLEDevice) -> str:
    details = dev.details if isinstance(dev.details, dict) else {}
    return (details.get("props") or {}).get("AddressType") or "public"


def is_bredr_error(exc: BaseException) -> bool:
    """True if BlueZ tried, and failed, a Bluetooth Classic connection.

    Depending on the BlueZ version and code path this is an org.bluez.Error.BREDR.* error,
    or another error name (e.g. org.bluez.Error.NotAvailable) whose detail is one of the
    "br-connection-*" reasons, such as br-connection-profile-unavailable.
    """
    name = getattr(exc, "dbus_error", None) or ""
    if name in BREDR_ERRORS or name.startswith("org.bluez.Error.BREDR."):
        return True
    details = getattr(exc, "dbus_error_details", None) or ""
    return details.startswith("br-connection-")


async def _call(path: str, interface: str, member: str, signature: str = "", body: list | None = None):
    """One method call on a fresh system-bus connection; returns the reply message."""
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        return await bus.call(Message(destination=BLUEZ, path=path, interface=interface, member=member,
                                      signature=signature, body=body or []))
    finally:
        bus.disconnect()


def _error(reply) -> str | None:
    from dbus_fast import MessageType

    if reply.message_type != MessageType.ERROR:
        return None
    detail = reply.body[0] if reply.body else ""
    return f"{reply.error_name}: {detail}" if detail else reply.error_name


async def prefer_le(dev: BLEDevice) -> bool:
    """Ask BlueZ to connect this device over LE. True if BlueZ accepted it."""
    path = device_path(dev)
    if not (available() and path):
        return False
    from dbus_fast import Variant

    try:
        reply = await _call(path, "org.freedesktop.DBus.Properties", "Set", "ssv",
                            ["org.bluez.Device1", "PreferredBearer", Variant("s", "le")])
        err = _error(reply)
    except Exception as e:  # noqa: BLE001 - best effort
        err = str(e)
    if err:
        _report("BlueZ: PreferredBearer not available (%s); will fall back to ConnectDevice if needed", err)
        return False
    _report("BlueZ: PreferredBearer set to le")
    return True


_reported = False


def _report(msg: str, *args) -> None:
    """Log at INFO the first time (shows which workaround applies), at DEBUG after that."""
    global _reported
    log.log(logging.DEBUG if _reported else logging.INFO, msg, *args)
    _reported = True


async def connect_le(dev: BLEDevice) -> None:
    """Re-create the device and connect it over LE with Adapter1.ConnectDevice."""
    path = device_path(dev)
    if not (available() and path):
        raise RuntimeError("BlueZ device path unknown")
    from dbus_fast import Variant

    adapter = path.rsplit("/", 1)[0]
    reply = await _call(adapter, "org.bluez.Adapter1", "RemoveDevice", "o", [path])
    err = _error(reply)
    if err and "DoesNotExist" not in err:
        log.debug("RemoveDevice: %s", err)
    props = {"Address": Variant("s", dev.address), "AddressType": Variant("s", address_type(dev))}
    reply = await _call(adapter, "org.bluez.Adapter1", "ConnectDevice", "a{sv}", [props])
    err = _error(reply)
    if err:
        raise RuntimeError(f"ConnectDevice over LE failed ({err})")
    await asyncio.sleep(0.5)  # let bleak's object manager see the new device and its Connected state
