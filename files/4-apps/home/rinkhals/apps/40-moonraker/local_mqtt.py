"""The printer's local MQTT broker, where gkapi takes LAN-mode commands.

The broker listens on 127.0.0.1:2883. Its login is the device account in
/userdata/app/gk/config/device_account.json, read by kobra. Clients here use
paho, which only the printer's Moonraker has; this module does not import it,
so code that the tests load without paho can use it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

LOCAL_MQTT_HOST = "127.0.0.1"
LOCAL_MQTT_PORT = 2883


@dataclass(frozen=True)
class MqttTarget:
    """This printer on its local broker: kobra's model and device ids and the
    broker login."""
    model_id: str
    device_id: str
    username: str
    password: str


def connect_local_broker(client: Any, target: MqttTarget) -> None:
    """Log a paho client in to the local broker and connect it (blocking)."""
    client.username_pw_set(target.username, target.password)
    client.connect(LOCAL_MQTT_HOST, LOCAL_MQTT_PORT)
