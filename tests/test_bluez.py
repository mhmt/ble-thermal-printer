"""BlueZ dual-mode workaround: D-Bus calls and the connect fallback, with D-Bus and bleak mocked."""
import asyncio
import unittest
from unittest import mock

from bleak.backends.device import BLEDevice
from bleak.exc import BleakDBusError

try:
    from dbus_fast import Message, MessageType
except ImportError:  # dbus-fast is only installed on Linux
    raise unittest.SkipTest("dbus-fast not installed")

from ble_thermal_printer import ble, bluez

PATH = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"
DEV = BLEDevice("AA:BB:CC:DD:EE:FF", "P1_TEST", {"path": PATH, "props": {"AddressType": "public"}})
BREDR = BleakDBusError("org.bluez.Error.BREDR.ProfileUnavailable", ["No more profiles to connect to"])


def ok():
    return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)


def err(name="org.bluez.Error.InvalidArguments", text="nope"):
    return Message.new_error(Message(path="/", member="x", serial=1), name, text)


class FakeCall:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def __call__(self, path, interface, member, signature="", body=None):
        self.calls.append((path, interface, member, signature, body))
        return self.replies.pop(0) if self.replies else ok()


def run(coro):
    return asyncio.run(coro)


@mock.patch.object(bluez, "available", return_value=True)
@mock.patch.object(bluez.asyncio, "sleep", mock.AsyncMock())
class BluezCalls(unittest.TestCase):
    def test_prefer_le(self, _):
        call = FakeCall(ok())
        with mock.patch.object(bluez, "_call", call):
            self.assertTrue(run(bluez.prefer_le(DEV)))
        (path, iface, member, sig, body), = call.calls
        self.assertEqual((path, iface, member, sig), (PATH, "org.freedesktop.DBus.Properties", "Set", "ssv"))
        self.assertEqual(body[:2], ["org.bluez.Device1", "PreferredBearer"])
        self.assertEqual(body[2].value, "le")

    def test_prefer_le_unsupported(self, _):
        with mock.patch.object(bluez, "_call", FakeCall(err("org.freedesktop.DBus.Error.InvalidArgs"))):
            self.assertFalse(run(bluez.prefer_le(DEV)))
        with mock.patch.object(bluez, "_call", mock.AsyncMock(side_effect=OSError("no bus"))):
            self.assertFalse(run(bluez.prefer_le(DEV)))

    def test_connect_le(self, _):
        call = FakeCall(ok(), ok())
        with mock.patch.object(bluez, "_call", call):
            run(bluez.connect_le(DEV))
        remove, connect = call.calls
        self.assertEqual(remove, ("/org/bluez/hci0", "org.bluez.Adapter1", "RemoveDevice", "o", [PATH]))
        self.assertEqual(connect[:4], ("/org/bluez/hci0", "org.bluez.Adapter1", "ConnectDevice", "a{sv}"))
        props = connect[4][0]
        self.assertEqual((props["Address"].value, props["AddressType"].value), ("AA:BB:CC:DD:EE:FF", "public"))

    def test_connect_le_failure(self, _):
        with mock.patch.object(bluez, "_call", FakeCall(ok(), err("org.bluez.Error.Failed", "boom"))):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                run(bluez.connect_le(DEV))

    def test_is_bredr_error(self, _):
        self.assertTrue(bluez.is_bredr_error(BREDR))
        # newer BlueZ reports the reason as the detail of another error name
        self.assertTrue(bluez.is_bredr_error(
            BleakDBusError("org.bluez.Error.NotAvailable", ["br-connection-profile-unavailable"])))
        self.assertTrue(bluez.is_bredr_error(
            BleakDBusError("org.bluez.Error.Failed", ["br-connection-page-timeout"])))
        self.assertFalse(bluez.is_bredr_error(
            BleakDBusError("org.bluez.Error.Failed", ["le-connection-abort-by-local"])))
        self.assertFalse(bluez.is_bredr_error(BleakDBusError("org.bluez.Error.NotAvailable", [])))
        self.assertFalse(bluez.is_bredr_error(BleakDBusError("org.bluez.Error.Failed", [])))
        self.assertFalse(bluez.is_bredr_error(TimeoutError()))


class FakeClient:
    instances = []
    connect_errors = []

    def __init__(self, dev, **_):
        self.mtu_size = 247
        self.is_connected = False
        FakeClient.instances.append(self)

    async def connect(self):
        if FakeClient.connect_errors:
            raise FakeClient.connect_errors.pop(0)
        self.is_connected = True

    async def start_notify(self, *_):
        pass


@mock.patch.object(ble, "find", mock.AsyncMock(return_value=DEV))
@mock.patch.object(ble, "BleakClient", FakeClient)
@mock.patch.object(bluez, "available", return_value=True)
@mock.patch.object(bluez, "prefer_le", mock.AsyncMock(return_value=False))
class ConnectFallback(unittest.TestCase):
    def setUp(self):
        FakeClient.instances = []

    def test_retries_over_le_after_bredr_error(self, _):
        FakeClient.connect_errors = [BREDR]
        with mock.patch.object(bluez, "connect_le", mock.AsyncMock()) as connect_le:
            p = ble.Printer()
            run(p.connect())
        connect_le.assert_awaited_once_with(DEV)
        self.assertEqual(len(FakeClient.instances), 2)
        self.assertTrue(p.is_connected)

    def test_retries_over_le_after_br_connection_reason(self, _):
        FakeClient.connect_errors = [
            BleakDBusError("org.bluez.Error.NotAvailable", ["br-connection-profile-unavailable"])]
        with mock.patch.object(bluez, "connect_le", mock.AsyncMock()) as connect_le:
            p = ble.Printer()
            run(p.connect())
        connect_le.assert_awaited_once_with(DEV)
        self.assertTrue(p.is_connected)

    def test_other_errors_propagate(self, _):
        FakeClient.connect_errors = [TimeoutError()]
        with mock.patch.object(bluez, "connect_le", mock.AsyncMock()) as connect_le:
            with self.assertRaises(TimeoutError):
                run(ble.Printer().connect())
        connect_le.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
