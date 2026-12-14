"""The printer's local MQTT broker, where gkapi takes LAN-mode commands.

The broker listens on 127.0.0.1, plain on 2883 and over TLS on 9883. Both
take the device account in /userdata/app/gk/config/device_account.json as
login. It allows one session per client id, so a client of our own uses an id
of its own (own_client_id) and never kicks another client off.

Shared by the Rinkhals UI's firmware check, which imports it from
/opt/rinkhals/lib, and by Moonraker's kobra component: the 40-moonraker app
copies this file into Moonraker's components at start. paho is imported inside the functions that
need it, so code that the tests load without paho can import this module.

The publish helpers block: run them off Moonraker's event loop when that
matters. They drive the paho loop themselves (no loop_start()), so paho never
reconnects on its own.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Optional

LOCAL_MQTT_HOST = "127.0.0.1"
LOCAL_MQTT_PORT = 2883
LOCAL_MQTT_TLS_PORT = 9883
DEVICE_ACCOUNT_PATH = "/userdata/app/gk/config/device_account.json"
LOOP_STEP_S = 0.25


class LocalMqttError(Exception):
    """A publish on the local broker did not go through."""


@dataclass(frozen=True)
class MqttTarget:
    """This printer on its local broker: kobra's model and device ids and the
    broker login."""
    model_id: str
    device_id: str
    username: str
    password: str


def read_broker_login() -> tuple[str, str]:
    """The broker's (username, password), from the device account file.

    Raises OSError when the file is missing, ValueError or KeyError when it
    is not the expected JSON.
    """
    with open(DEVICE_ACCOUNT_PATH, "r") as f:
        data = json.load(f)
    return data["username"], data["password"]


def own_client_id(device_id: str, purpose: str) -> str:
    """A client id for a Rinkhals client that is not taken by gkapi or the
    cloud2lan-bridge, for example "<device id>-rinkhals-ota"."""
    return f"{device_id}-rinkhals-{purpose}"


def connect_local_broker(client: Any, target: MqttTarget) -> None:
    """Log a paho client in to the local broker and connect it (blocking)."""
    client.username_pw_set(target.username, target.password)
    client.connect(LOCAL_MQTT_HOST, LOCAL_MQTT_PORT)


def publish_no_ack(target: MqttTarget, topic: str, payload: str, timeout_s: float) -> bool:
    """Connect, publish at QoS 1 once connected, disconnect. Fire and forget.

    True once publish() was called within timeout_s; the broker's ack is not
    awaited, so the message may still be in flight when the client disconnects.
    Uses paho's default client id.
    """
    import paho.mqtt.client as paho

    published = False

    def on_connect(client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        nonlocal published
        client.publish(topic, payload=payload, qos=1)
        published = True

    client = paho.Client(protocol=paho.MQTTv5)
    client.on_connect = on_connect
    connect_local_broker(client, target)

    deadline = time.time() + timeout_s
    while not published:
        if time.time() > deadline:
            break
        client.loop(timeout=LOOP_STEP_S)

    client.disconnect()
    return published


def publish_acked(target: MqttTarget, topic: str, payload: str, timeout_s: float,
                  client_id: Optional[str] = None) -> None:
    """Connect, publish at QoS 1, wait for the broker's ack, disconnect.

    Raises LocalMqttError when the connection fails, the broker closes it, or
    the broker does not ack within timeout_s. The broker allows one session per client id and
    drops the older one, so pass an id of your own, never gkapi's or
    cloud2lan-bridge's; None uses paho's default (a random id).
    """
    import paho.mqtt.client as paho

    if client_id is None:
        client = paho.Client(protocol=paho.MQTTv5)
    else:
        client = paho.Client(client_id=client_id, protocol=paho.MQTTv5)
    dropped: list[str] = []

    # paho 1.x callback signature, as kobra.py's clients use.
    def on_disconnect(client: Any, userdata: Any, rc: Any, properties: Any = None) -> None:
        dropped.append(str(rc))

    client.on_disconnect = on_disconnect
    try:
        connect_local_broker(client, target)
    except OSError as e:
        raise LocalMqttError(f"could not connect to the local broker: {e}") from e
    try:
        message = client.publish(topic, payload=payload, qos=1)
        deadline = time.monotonic() + timeout_s
        while not message.is_published():
            if dropped:
                raise LocalMqttError(f"broker closed the connection: {dropped[0]}")
            if time.monotonic() > deadline:
                raise LocalMqttError(f"publish to {topic} not acknowledged within {timeout_s:g}s")
            client.loop(timeout=LOOP_STEP_S)
    finally:
        client.disconnect()
