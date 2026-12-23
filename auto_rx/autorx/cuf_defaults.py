#!/usr/bin/env python
#
#   radiosonde_auto_rx (cuf fork) - built-in MQTT broker
#
#   Used when station.cfg has 'mqtt_hostname = default', or has no [mqtt] section.
#   The login is public by design: the broker must only allow it to publish below
#   the topic prefix, and never to subscribe.
#
#   While the hostname is empty, the built-in broker is not used and MQTT stays off.
#
DEFAULT_BROKER = {
    "mqtt_hostname": "",
    "mqtt_port": 8883,
    "mqtt_use_ssl": True,
    "mqtt_username": "autorx",
    "mqtt_password": "autorx",
    "mqtt_topic_prefix": "sondes/",
}
