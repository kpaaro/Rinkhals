"""The external spool setting over gkapi's local MQTT broker: the message, LAN
mode, the session it uses, and the screen's material list.

mmu_ace_printer_filament_sync is pure (stdlib only; paho is imported inside the publish), so it
is loaded here by file path with no Moonraker shims, and paho is a fake module.
The external spool sync that goes through it is tested in test_mmu_bypass.py
(MmuAceExternalSpoolSyncTests).
"""

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "files/4-apps/home/rinkhals/apps/40-moonraker/mmu_ace_printer_filament_sync.py"
)


def load_printer_filament_sync_module():
    name = "mmu_ace_printer_filament_sync_under_test"
    spec = importlib.util.spec_from_file_location(name, MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks its module up while building the class.
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


PRINTER_FILAMENT_SYNC = load_printer_filament_sync_module()
TARGET = PRINTER_FILAMENT_SYNC.MqttTarget(model_id="20025", device_id="dev123", username="user", password="pw")
PETG_ORANGE = PRINTER_FILAMENT_SYNC.ExtSpoolInfo(material=PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.PETG, rgb=(255, 136, 0))


class PrinterFilamentSyncTests(unittest.IsolatedAsyncioTestCase):
    """What PrinterFilamentSync publishes, given a publish function to record it."""

    def _client(self, target=TARGET, publish=None):
        self.published = []

        def record(target, payload, host, port, timeout):
            self.published.append((target, json.loads(payload), host, port))

        return PRINTER_FILAMENT_SYNC.PrinterFilamentSync(lambda: target, publish=publish or record)

    async def test_sends_the_slicer_extfilbox_set_info_on_the_local_broker(self):
        await self._client().set_ext_spool(PETG_ORANGE)

        [(target, message, host, port)] = self.published
        self.assertEqual(target.extfilbox_topic,
                         "anycubic/anycubicCloud/v1/slicer/printer/20025/dev123/extfilbox")
        self.assertEqual((host, port), ("127.0.0.1", 2883))
        self.assertEqual(message["type"], "extfilbox")
        self.assertEqual(message["action"], "setInfo")
        self.assertEqual(message["data"], {"type": "PETG", "color": [255, 136, 0]})
        self.assertTrue(message["msgid"])
        self.assertIsInstance(message["timestamp"], int)

    async def test_outside_lan_mode_nothing_is_published(self):
        with self.assertRaises(PRINTER_FILAMENT_SYNC.NotInLanMode):
            await self._client(target=None).set_ext_spool(PETG_ORANGE)

        self.assertEqual(self.published, [])

    async def test_a_publish_failure_is_a_sync_error(self):
        def refuse(*args):
            raise ConnectionRefusedError("refused")

        with self.assertRaises(PRINTER_FILAMENT_SYNC.PrinterFilamentSyncError):
            await self._client(publish=refuse).set_ext_spool(PETG_ORANGE)


class FakePahoClient:
    """paho 1.x Client, enough for _paho_publish. drop_after_loops: the broker
    closes the connection after that many loop() calls, before the ack."""

    instances = []

    def __init__(self, client_id="", protocol=None):
        self.client_id = client_id
        self.calls = []
        self.on_disconnect = None
        self.drop_after_loops = None
        self.ack_after_loops = 1
        self._loops = 0
        self._published = False
        FakePahoClient.instances.append(self)

    def username_pw_set(self, username, password):
        self.calls.append(("login", username, password))

    def connect(self, host, port):
        self.calls.append(("connect", host, port))

    def publish(self, topic, payload, qos):
        self.calls.append(("publish", topic, qos))
        return types.SimpleNamespace(is_published=lambda: self._published)

    def loop(self, timeout):
        self._loops += 1
        if self.drop_after_loops is not None and self._loops >= self.drop_after_loops:
            self.on_disconnect(self, None, 7, None)
        elif self._loops >= self.ack_after_loops:
            self._published = True

    def loop_start(self):
        self.calls.append(("loop_start",))

    def reconnect(self):
        self.calls.append(("reconnect",))

    def disconnect(self):
        self.calls.append(("disconnect",))


class PahoPublishTests(unittest.TestCase):
    """_paho_publish: its own session, no reconnect. The broker allows one
    session per client id, so reusing gkapi's or cloud2lan-bridge's id, or
    paho reconnecting, would drop theirs (as the OTA check did to the bridge)."""

    def setUp(self):
        FakePahoClient.instances = []
        client_module = types.ModuleType("paho.mqtt.client")
        client_module.Client = FakePahoClient
        client_module.MQTTv5 = 5
        paho = types.ModuleType("paho")
        paho.mqtt = types.ModuleType("paho.mqtt")
        paho.mqtt.client = client_module
        patcher = mock.patch.dict(sys.modules, {
            "paho": paho, "paho.mqtt": paho.mqtt, "paho.mqtt.client": client_module})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_publishes_under_its_own_client_id_and_disconnects(self):
        PRINTER_FILAMENT_SYNC._paho_publish(TARGET, "{}", "127.0.0.1", 2883, 5.0)

        [client] = FakePahoClient.instances
        self.assertEqual(client.client_id, "dev123-rinkhals-extfilbox")
        self.assertNotIn(client.client_id, ("dev123", ""))
        self.assertEqual(client.calls, [
            ("login", "user", "pw"),
            ("connect", "127.0.0.1", 2883),
            ("publish", TARGET.extfilbox_topic, 1),
            ("disconnect",),
        ])

    def test_a_dropped_connection_ends_the_send_without_reconnecting(self):
        def drop_first(*args, **kwargs):
            client = FakePahoClient(*args, **kwargs)
            client.drop_after_loops = 1
            return client

        with mock.patch.object(sys.modules["paho.mqtt.client"], "Client", drop_first):
            with self.assertRaisesRegex(PRINTER_FILAMENT_SYNC.PrinterFilamentSyncError, "closed the connection"):
                PRINTER_FILAMENT_SYNC._paho_publish(TARGET, "{}", "127.0.0.1", 2883, 5.0)

        [client] = FakePahoClient.instances
        self.assertNotIn(("reconnect",), client.calls)
        self.assertNotIn(("loop_start",), client.calls)
        self.assertEqual(client.calls[-1], ("disconnect",))


class ExtSpoolModelTests(unittest.TestCase):
    def test_to_params_and_hex_are_the_screen_shape(self):
        self.assertEqual(PETG_ORANGE.to_params(), {"type": "PETG", "color": [255, 136, 0]})
        self.assertEqual(PETG_ORANGE.hex, "FF8800")

    def test_material_parse(self):
        for member in PRINTER_FILAMENT_SYNC.ExtSpoolMaterial:
            with self.subTest(member=member):
                self.assertIs(PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.parse(member.value), member)
        self.assertIs(PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.parse("  pla   silk "), PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.PLA_SILK)
        self.assertIsNone(PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.parse("Nylon-X"))
        self.assertIsNone(PRINTER_FILAMENT_SYNC.ExtSpoolMaterial.parse(None))


if __name__ == "__main__":
    unittest.main()


class PrinterFilamentSyncScopeTests(unittest.TestCase):
    def test_the_setting_picks_which_printer_settings_are_sent(self):
        Scope = PRINTER_FILAMENT_SYNC.PrinterFilamentSyncScope
        cases = [
            # (setting, ACE slots, external spool)
            ("all", True, True),
            ("ACE", True, False),
            (" external ", False, True),
            ("off", False, False),
            ("true", False, False),  # unknown, so off
        ]
        for raw, ace, external in cases:
            with self.subTest(raw):
                scope = Scope.parse(raw)
                self.assertEqual((scope.ace, scope.external), (ace, external))
