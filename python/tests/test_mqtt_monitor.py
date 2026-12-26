"""mqtt_monitor.on_message with the messages the Opta deploy sketches publish.

The three JSON examples are the ones documented in opta_deploy_tcp_client_mqtt.ino
(valid OK, valid NG, unparseable camera text); the monitor must also survive a
payload that is not JSON. No broker is used: on_message is called directly.
"""
import os
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
mqtt_monitor = pytest.importorskip("mqtt_monitor", reason="needs paho-mqtt (python/requirements.txt)")

TOPIC = mqtt_monitor.MQTT_TOPIC


def deliver(payload):
    mqtt_monitor.on_message(None, None, SimpleNamespace(topic=TOPIC, payload=payload))


def test_topic_is_the_one_the_sketches_publish_to():
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for sketch in ("opta_deploy_tcp_client_mqtt", "opta_deploy_tcp_server_mqtt"):
        with open(os.path.join(here, "arduino", sketch, sketch + ".ino"), encoding="utf-8") as f:
            assert re.search(r'MQTT_TOPIC\s*=\s*"' + re.escape(TOPIC) + '"', f.read()), sketch


@pytest.mark.parametrize("payload, expected", [
    (b'{"x":12.500,"y":30.200,"theta":45.000,"result":"OK","valid":true,"cycle":5,"raw":"12.5;30.2;45.0;OK;"}',
     "result=OK  x=12.5 y=30.2 theta=45.0 valid=True cycle=5 raw='12.5;30.2;45.0;OK;'"),
    (b'{"x":10.000,"y":20.000,"theta":5.000,"result":"NG","valid":true,"cycle":6,"raw":"10;20;5;NG;"}',
     "result=NG  x=10.0 y=20.0 theta=5.0 valid=True cycle=6 raw='10;20;5;NG;'"),
    (b'{"x":null,"y":null,"theta":null,"result":"NG","valid":false,"cycle":7,"raw":"garbage"}',
     "result=NG  x=None y=None theta=None valid=False cycle=7 raw='garbage'"),
])
def test_documented_opta_messages_are_printed_field_by_field(capsys, payload, expected):
    deliver(payload)
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("payload", [b"not json", b"\xff\xfe", b"[1, 2]", b'"text"'])
def test_payloads_that_are_not_a_json_object_are_printed_raw(capsys, payload):
    deliver(payload)
    assert f"{TOPIC}: {payload!r}" in capsys.readouterr().out
