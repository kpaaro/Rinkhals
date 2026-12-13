"""Sends the external spool setting to gkapi, Anycubic's printer API process.

The setting goes out as an extfilbox setInfo message on the printer's local
MQTT broker (127.0.0.1:2883), the way the slicer sends it. gkapi saves it to
/useremain/dev/ext_filament and pushes custom_status.filament_info_update to
the stock touchscreen (K3SysUi), which redraws at once. Only gkapi's MQTT
handler pushes that update; its local RPC Filament/SetInfo saves without
redrawing (found with Ghidra, checked on a KS1 with firmware 2.7.3.5).

The local broker carries this only in LAN mode, the same condition kobra.py
uses to start prints over MQTT; otherwise nothing is sent.

Split out of mmu_ace.py because it is self-contained.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable, Optional

PRINTER_FILAMENT_SYNC_MQTT_HOST = "127.0.0.1"
PRINTER_FILAMENT_SYNC_MQTT_PORT = 2883
PRINTER_FILAMENT_SYNC_MQTT_TIMEOUT_S = 5.0


class PrinterFilamentSyncScope(StrEnum):
    """[mmu_ace] printer_filament_sync: which of the printer's filament
    settings a Spoolman spool is sent to. StrEnum, so a member still equals
    and prints as the setting's own text."""
    OFF = "off"  # nothing is sent (the default)
    ALL = "all"  # ACE slots and the external spool
    ACE = "ace"  # untagged ACE slots only
    EXTERNAL = "external"  # the external spool only

    @classmethod
    def parse(cls, raw) -> "PrinterFilamentSyncScope":
        """The member for raw, case-insensitive; OFF for anything unknown."""
        try:
            return cls(str(raw).strip().lower())
        except ValueError:
            return cls.OFF

    @property
    def ace(self) -> bool:
        return self in (PrinterFilamentSyncScope.ALL, PrinterFilamentSyncScope.ACE)

    @property
    def external(self) -> bool:
        return self in (PrinterFilamentSyncScope.ALL, PrinterFilamentSyncScope.EXTERNAL)


class ExtSpoolMaterial(StrEnum):
    """The external spool materials the stock touchscreen offers.

    Read from K3SysUi's material tables (KS1 2.7.3.5). Anything else is not
    sent: the screen has no entry to show it with.
    """
    PLA = "PLA"
    PLA_PLUS = "PLA+"
    PLA_SILK = "PLA Silk"
    PLA_MATTE = "PLA Matte"
    PLA_METAL = "PLA Metal"
    PLA_MARBLE = "PLA Marble"
    PLA_GLOW = "PLA Glow"
    PLA_GALAXY = "PLA Galaxy"
    PLA_CF = "PLA-CF"
    PETG = "PETG"
    PETG_CF = "PETG-CF"
    ABS = "ABS"
    ASA = "ASA"
    TPU = "TPU"
    TPU_95A = "TPU 95A"
    PVA = "PVA"
    PA = "PA"
    PC = "PC"

    @classmethod
    def parse(cls, value: str) -> Optional["ExtSpoolMaterial"]:
        """The member a material name means, ignoring case and spacing, or None."""
        wanted = " ".join(str(value or "").split()).casefold()
        for member in cls:
            if member.value.casefold() == wanted:
                return member
        return None


@dataclass(frozen=True)
class ExtSpoolInfo:
    """gkapi's external spool setting: the data of an extfilbox setInfo."""
    material: ExtSpoolMaterial
    rgb: tuple[int, int, int]

    def to_params(self) -> dict[str, Any]:
        return {"type": self.material.value, "color": list(self.rgb)}

    @property
    def hex(self) -> str:
        return "{:02X}{:02X}{:02X}".format(*self.rgb)


class PrinterFilamentSyncError(Exception):
    pass


class NotInLanMode(PrinterFilamentSyncError):
    """The printer is not in LAN mode, so its local broker does not reach gkapi."""


@dataclass(frozen=True)
class MqttTarget:
    """This printer on its local broker: kobra's model and device ids and the
    broker login from /userdata/app/gk/config/device_account.json."""
    model_id: str
    device_id: str
    username: str
    password: str

    @property
    def client_id(self) -> str:
        """Our own session id: gkapi and cloud2lan-bridge hold theirs, and the
        broker drops the older session when an id is reused."""
        return f"{self.device_id}-rinkhals-extfilbox"

    @property
    def extfilbox_topic(self) -> str:
        return f"anycubic/anycubicCloud/v1/slicer/printer/{self.model_id}/{self.device_id}/extfilbox"


def extfilbox_set_info(info: ExtSpoolInfo) -> dict[str, Any]:
    """The extfilbox setInfo message, as the slicer sends it."""
    return {
        "type": "extfilbox",
        "action": "setInfo",
        "msgid": str(uuid.uuid4()),
        "timestamp": int(time.time() * 1000),
        "data": info.to_params(),
    }


PublishFn = Callable[[MqttTarget, str, str, int, float], None]


def _paho_publish(target: MqttTarget, payload: str, host: str, port: int, timeout: float) -> None:
    """Blocking: connect, publish at QoS 1, wait for the broker's ack, disconnect.

    The broker allows one session per client id and drops the older one, so
    this uses its own id (MqttTarget.client_id), never gkapi's or
    cloud2lan-bridge's. The loop is driven here, not with loop_start(), so
    paho never reconnects on its own: a dropped connection ends the send.
    paho is imported here: only the printer's Moonraker has it.
    """
    import paho.mqtt.client as paho
    client = paho.Client(client_id=target.client_id, protocol=paho.MQTTv5)
    client.username_pw_set(target.username, target.password)
    dropped: list[str] = []

    # paho 1.x callback, as kobra.py's clients in the same Moonraker use.
    def on_disconnect(client: Any, userdata: Any, rc: Any, properties: Any = None) -> None:
        dropped.append(str(rc))

    client.on_disconnect = on_disconnect
    client.connect(host, port)
    try:
        message = client.publish(target.extfilbox_topic, payload=payload, qos=1)
        deadline = time.monotonic() + timeout
        while not message.is_published():
            if dropped:
                raise PrinterFilamentSyncError(f"broker closed the connection: {dropped[0]}")
            if time.monotonic() > deadline:
                raise PrinterFilamentSyncError(f"extfilbox setInfo not acknowledged within {timeout:g}s")
            client.loop(timeout=0.25)
    finally:
        client.disconnect()


class PrinterFilamentSync:
    """Publishes the external spool setting on the local broker.

    target() gives where, or None when the printer is not in LAN mode. paho is
    blocking, so the publish runs in an executor thread, off Moonraker's loop.
    """

    def __init__(self, target: Callable[[], Optional[MqttTarget]],
                 host: str = PRINTER_FILAMENT_SYNC_MQTT_HOST, port: int = PRINTER_FILAMENT_SYNC_MQTT_PORT,
                 timeout: float = PRINTER_FILAMENT_SYNC_MQTT_TIMEOUT_S, publish: PublishFn = _paho_publish):
        self._target = target
        self.host = host
        self.port = port
        self.timeout = timeout
        self._publish = publish

    async def set_ext_spool(self, info: ExtSpoolInfo) -> None:
        target = self._target()
        if target is None:
            raise NotInLanMode("printer not in LAN mode")
        payload = json.dumps(extfilbox_set_info(info))
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None, self._publish, target, payload, self.host, self.port, self.timeout)
        except PrinterFilamentSyncError:
            raise
        except Exception as e:
            raise PrinterFilamentSyncError(f"extfilbox setInfo on {self.host}:{self.port}: {e}") from e
