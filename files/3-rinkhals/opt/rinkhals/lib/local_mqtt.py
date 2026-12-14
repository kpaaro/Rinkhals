"""The printer's local MQTT broker, where gkapi takes LAN-mode commands.

The broker listens on 127.0.0.1, plain on 2883 and over TLS on 9883. Both
take the device account in /userdata/app/gk/config/device_account.json as
login. It allows one session per client id, so a client of our own uses an id
of its own (own_client_id) and never kicks another client off.

Shared by anycubic_cloud (the Anycubic OTA check of the Rinkhals UI and the
60-firmware-collector app), which imports it from /opt/rinkhals/lib, and by
Moonraker's kobra component: the 40-moonraker app copies this file into
Moonraker's components at start. paho is imported inside the functions that
need it, so code that the tests load without paho can import this module.

anycubic_cloud drives its own paho 2.x client and uses only the dataclasses,
local_broker, read_broker_login and own_client_id. The publish helpers are
for Moonraker's paho 1.x (no callback_api_version, 1.x callback signatures). They block: run them off
Moonraker's event loop when that matters. They drive the paho loop
themselves (no loop_start()), so paho never reconnects on its own.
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


@dataclass(frozen=True)
class Broker:
    """An MQTT broker and the login a client uses on it."""
    name: str
    host: str
    port: int
    tls: bool
    username: str
    password: str
    client_id: Optional[str] = None  # None: paho's default (a random id)


@dataclass(frozen=True)
class MqttTarget:
    """A printer on a broker: the model and device ids in its topics."""
    model_id: Optional[str]  # None: the UI check on a printer without api.cfg
    device_id: str
    broker: Broker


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


def local_broker(username: str, password: str, tls: bool = False,
                 client_id: Optional[str] = None) -> Broker:
    """The printer's local broker: plain on LOCAL_MQTT_PORT, or TLS on
    LOCAL_MQTT_TLS_PORT."""
    return Broker("Local MQTT broker", LOCAL_MQTT_HOST, LOCAL_MQTT_TLS_PORT if tls else LOCAL_MQTT_PORT,
                  tls, username, password, client_id)


def connect_plain(client: Any, broker: Broker) -> None:
    """Log a paho client in to a broker without TLS and connect it (blocking)."""
    client.username_pw_set(broker.username, broker.password)
    client.connect(broker.host, broker.port)


def publish_no_ack(target: MqttTarget, topic: str, payload: str, timeout_s: float) -> bool:
    """Connect, publish at QoS 1 once connected, disconnect. Fire and forget.

    True once publish() was called within timeout_s; the broker's ack is not
    awaited, so the message may still be in flight when the client disconnects.
    Uses the broker's client id, or paho's default when it has none.
    """
    import paho.mqtt.client as paho

    published = False

    def on_connect(client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        nonlocal published
        client.publish(topic, payload=payload, qos=1)
        published = True

    if target.broker.client_id is None:
        client = paho.Client(protocol=paho.MQTTv5)
    else:
        client = paho.Client(client_id=target.broker.client_id, protocol=paho.MQTTv5)
    client.on_connect = on_connect
    connect_plain(client, target.broker)

    deadline = time.time() + timeout_s
    while not published:
        if time.time() > deadline:
            break
        client.loop(timeout=LOOP_STEP_S)

    client.disconnect()
    return published
