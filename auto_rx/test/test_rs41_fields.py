#!/usr/bin/env python
#
#   Tests for the RS41 full field decoder, its MQTT output and the MQTT defaults.
#   Run in the auto_rx directory:  python3 test/test_rs41_fields.py
#
import base64
import json
import os
import random
import struct
import sys
import unittest
from configparser import RawConfigParser
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from autorx import config as autorx_config
from autorx import mqttclient
from autorx.decode import SondeDecoder
from autorx.rs41_fields import RS41FieldDecoder, crc16, split_blocks


def load(name):
    with open(os.path.join(_HERE, "data", name)) as _f:
        return bytes.fromhex(_f.read().strip())


GPS_FRAME = load("rs41_gps.hex")  # V1210656, 2023, blocks 7C1E 7D59 7B15
GNSS_FRAME = load("rs41_gnss.hex")  # Y2349042, 2026, blocks 8226 8329


def with_fragment(frame, index, data, number=None):
    """ Return the GPS frame with another calibration fragment, and a correct CRC. """
    _frame = bytearray(frame)
    _start = 0x39 + 2
    if number is not None:
        struct.pack_into("<H", _frame, _start, number)
    _frame[_start + 23] = index
    _frame[_start + 24 : _start + 40] = data
    struct.pack_into("<H", _frame, _start + 40, crc16(_frame[_start : _start + 40]))
    return bytes(_frame)


def calibration_area():
    _area = bytearray(51 * 16)
    struct.pack_into("<I", _area, 0x015, 20506)
    struct.pack_into("<h", _area, 0x027, -1)
    struct.pack_into("<f", _area, 0x03D, 750.0)
    struct.pack_into("<f", _area, 0x041, float("nan"))
    struct.pack_into("<2f", _area, 0x210, 1001.5, 1001.25)
    _area[0x218:0x221] = b"RS41-SGP\x00"
    _area[0x22C:0x235] = b"L1123553\x00"
    struct.pack_into("<hhHBBbbHBB", _area, 0x320, -1, 120, 60, 7, 0, -20, -15, 800, 1, 2)
    struct.pack_into("<H", _area, 0, crc16(_area[2:0x320]))
    return _area


class FrameTests(unittest.TestCase):
    def test_gps_frame(self):
        _d = RS41FieldDecoder().decode(GPS_FRAME)
        self.assertEqual([_b["id"] for _b in _d["blocks"]], ["7928", "7A2A", "7C1E", "7D59", "7B15", "7611"])
        self.assertTrue(all(_b["crc_ok"] for _b in _d["blocks"]))
        self.assertEqual(_d["status"]["serial"], "V1210656")
        self.assertEqual(_d["status"]["frame"], 4663)
        self.assertEqual(_d["status"]["humidity_heater_pwm"], 94)
        self.assertEqual(_d["status"]["errors"], [])
        self.assertEqual(_d["meas"]["temperature"], [137905, 130925, 190079])
        self.assertEqual(_d["gps"]["sats_used"], 13)
        self.assertEqual(_d["gps"]["pdop"], 1.3)
        self.assertEqual(_d["gps"]["min_pseudorange_m"], 20031921)
        self.assertEqual(len(_d["gps_sats"]), 12)
        self.assertEqual(
            _d["gps_sats"][3],
            {"prn": 24, "quality": 7, "cno_dbhz": 44, "pseudorange_delta_raw": 19, "doppler_raw": -16568},
        )

    def test_gnss_frame(self):
        _d = RS41FieldDecoder().decode(GNSS_FRAME)
        self.assertEqual(_d["status"]["serial"], "Y2349042")
        self.assertEqual(_d["gnss"]["utc"], "2026-06-30T11:19:07.00Z")
        self.assertEqual(len(_d["gnss"]["sats"]), 24)
        self.assertEqual(_d["gnss"]["sats"][0], {"sv": "G01", "status_raw": 7})
        self.assertEqual(_d["meas"]["pressure_sensor_temperature_c"], -9.93)
        # Unknown block is passed on as it is.
        self.assertEqual(_d["blocks"][0], {"id": "960A", "crc_ok": True, "data": "b1008b8df8b7f32f9c47"})

    def test_unused_satellite_slot_keeps_order(self):
        _frame = bytearray(GPS_FRAME)
        _info = 0x93 + 2
        _frame[_info + 6] = 0xFF  # First slot unused
        struct.pack_into("<H", _frame, _info + 30, crc16(_frame[_info : _info + 30]))
        _sats = RS41FieldDecoder().decode(bytes(_frame))["gps_sats"]
        self.assertEqual(len(_sats), 11)
        self.assertEqual((_sats[2]["prn"], _sats[2]["pseudorange_delta_raw"]), (24, 19))

    def test_damaged_block_loses_only_that_block(self):
        _frame = bytearray(GPS_FRAME)
        _frame[0x65 + 5] ^= 0xFF  # In 7A2A
        _d = RS41FieldDecoder().decode(bytes(_frame))
        self.assertNotIn("meas", _d)
        self.assertIn("gps", _d)
        self.assertEqual(_d["blocks"][1], {"id": "7A2A", "crc_ok": False})

    def test_no_valid_status(self):
        _frame = bytearray(GPS_FRAME)
        _frame[0x3D] ^= 0xFF
        self.assertIsNone(RS41FieldDecoder().decode(bytes(_frame)))

    def test_damaged_frames_never_raise(self):
        _random = random.Random(41)
        _decoder = RS41FieldDecoder()
        for _frame in (GPS_FRAME, GNSS_FRAME):
            for _length in range(len(_frame)):
                _decoder.decode(_frame[:_length])
            for _ in range(2000):
                _bad = bytearray(_frame)
                for _k in range(_random.randint(1, 30)):
                    _bad[_random.randrange(len(_bad))] = _random.randrange(256)
                json.dumps(_decoder.decode(bytes(_bad)), allow_nan=False)

    def test_valid_crc_with_unknown_length(self):
        # A known ID with an unexpected length must be passed on as unknown data.
        _payload = b"\x01\x02\x03"
        _block = b"\x7a\x03" + _payload + struct.pack("<H", crc16(_payload))
        _frame = GPS_FRAME[:0x65] + _block
        _d = RS41FieldDecoder().decode(_frame)
        self.assertEqual(_d["blocks"][1], {"id": "7A03", "crc_ok": True, "data": "010203"})

    def test_xdata(self):
        _payload = b"\x0101010123ABC"
        _block = b"\x7e" + bytes([len(_payload)]) + _payload + struct.pack("<H", crc16(_payload))
        _d = RS41FieldDecoder().decode(GPS_FRAME[:0x65] + _block + _block)
        self.assertEqual(_d["xdata"], ["01010123ABC"] * 2)


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.decoder = RS41FieldDecoder(calibration_interval=100, clock=lambda: self.now)
        self.area = calibration_area()

    def feed(self, index, number=None):
        return self.decoder.decode(
            with_fragment(GPS_FRAME, index, self.area[index * 16 : index * 16 + 16], number)
        )

    def test_complete_set(self):
        for _i in range(50):
            self.assertNotIn("calibration", self.feed(_i))
        _d = self.feed(50, number=5000)
        self.assertEqual(_d["config"]["firmware_version"], 20506)
        self.assertEqual(_d["config"]["sonde_model"], "RS41-SGP")
        self.assertEqual(_d["config"]["mainboard_serial"], "L1123553")
        self.assertEqual(_d["config"]["launch_site_pressure_hpa"], [1001.5, 1001.25])
        self.assertEqual(_d["runtime"]["cpu_temperature_c"], -20)
        self.assertEqual(_d["runtime"]["received_in_frame"], 5000)
        self.assertEqual(base64.b64decode(_d["calibration"]["data"]), bytes(self.area))
        self.assertEqual(_d["calibration"]["coefficients"]["ref_resistor_low_ohm"], 750.0)
        self.assertIsNone(_d["calibration"]["coefficients"]["ref_resistor_high_ohm"])
        json.dumps(_d, allow_nan=False)
        # Not repeated until the interval has passed.
        self.now = 99
        self.assertNotIn("calibration", self.feed(3))
        self.now = 100
        self.assertIn("calibration", self.feed(3))

    def test_runtime_fragment_is_updated(self):
        self.assertEqual(self.feed(50)["runtime"]["cpu_temperature_c"], -20)
        struct.pack_into("<b", self.area, 0x328, -35)
        self.assertEqual(self.feed(50, number=4714)["runtime"]["cpu_temperature_c"], -35)
        _d = self.feed(1, number=4715)
        self.assertEqual(_d["runtime"]["received_in_frame"], 4714)

    def test_field_over_two_fragments_waits_for_both(self):
        # Sonde model is at 0x218..0x221, in fragments 0x21 and 0x22.
        self.assertNotIn("sonde_model", self.feed(0x21).get("config", {}))
        self.assertEqual(self.feed(0x22)["config"]["sonde_model"], "RS41-SGP")

    def test_wrong_checksum_is_not_sent(self):
        self.area[0x100] ^= 1
        for _i in range(51):
            _d = self.feed(_i)
        self.assertNotIn("calibration", _d)

    def test_old_sondes_are_forgotten(self):
        self.decoder.max_sondes = 1
        self.feed(1)
        self.decoder.decode(GNSS_FRAME)
        self.assertEqual(list(self.decoder.sondes), ["Y2349042"])


def make_line(raw):
    return json.dumps(
        {
            "type": "RS41", "frame": 4663, "id": "V1210656", "datetime": "2023-10-04T18:22:15.999Z",
            "lat": 60.8, "lon": 24.1, "alt": 15221.1, "vel_h": 18.0, "heading": 88.5, "vel_v": 5.9,
            "sats": 13, "batt": 2.6, "subtype": "RS41-SG", "version": sys.modules["autorx"].__version__,
            "rawfrm": raw,
        }
    ).encode()


class DecoderLineTests(unittest.TestCase):
    """ The real SondeDecoder line handler, without starting a SDR. """

    def handle(self, upload_raw_frames):
        _out = []
        _d = SondeDecoder.__new__(SondeDecoder)
        _d.__dict__.update(
            sonde_type="RS41", sonde_freq=403000000, udp_mode=False, raw_file=None,
            rtl_device_idx="0", sdr_type="RTLSDR", sdr_hostname="", sdr_port=0,
            rs41_subframe_uploads=[], demod_stats=None, telem_filter=None, decoder_start_time=0,
            enable_realtime_filter=True, last_positions={}, upload_raw_frames=upload_raw_frames,
            exporters=[_out.append], close_on_encrypted=True,
        )
        self.assertEqual(_d.handle_decoder_line(make_line(GPS_FRAME.hex())), "OK")
        return _out[0]

    def test_raw_frame_not_for_sondehub_by_default(self):
        _t = self.handle(False)
        self.assertNotIn("rawfrm", _t)
        self.assertEqual(_t["rs41_raw"], GPS_FRAME.hex())
        self.assertNotIn("raw", mqttclient.telem_to_sondehub_format(_t))

    def test_raw_frame_for_sondehub_when_enabled(self):
        self.assertIn("raw", mqttclient.telem_to_sondehub_format(self.handle(True)))


class MQTTFieldTests(unittest.TestCase):
    def setUp(self):
        self.client = mqttclient.MQTTClient.__new__(mqttclient.MQTTClient)
        self.client.rs41_decoder = RS41FieldDecoder()

    def test_fields_added(self):
        _t = {"serial": "V1210656"}
        self.client.add_rs41_fields(_t, GPS_FRAME.hex())
        self.assertEqual(base64.b64decode(_t["raw"]), GPS_FRAME)
        self.assertEqual(_t["rs41"]["status"]["frame"], 4663)

    def test_bad_raw_frame_keeps_telemetry(self):
        _t = {"serial": "V1210656"}
        self.client.add_rs41_fields(_t, "not hex")
        self.assertEqual(_t, {"serial": "V1210656"})


class MQTTConfigTests(unittest.TestCase):
    BROKER = {
        "mqtt_hostname": "broker.example", "mqtt_port": 8883, "mqtt_use_ssl": True,
        "mqtt_username": "u", "mqtt_password": "p", "mqtt_topic_prefix": "sondes/",
    }

    def read(self, text, broker=None):
        _config = RawConfigParser()
        _config.read_string(text)
        with mock.patch.object(autorx_config, "DEFAULT_BROKER", broker or self.BROKER):
            return autorx_config.read_mqtt_config(_config)

    def test_missing_section_uses_builtin(self):
        self.assertEqual(self.read(""), {"mqtt_enabled": True, **self.BROKER})

    def test_default_hostname_ignores_other_settings(self):
        _c = self.read("[mqtt]\nmqtt_enabled = True\nmqtt_hostname = default\nmqtt_port = 1883")
        self.assertEqual(_c, {"mqtt_enabled": True, **self.BROKER})

    def test_off_is_respected(self):
        self.assertFalse(self.read("[mqtt]\nmqtt_enabled = False\nmqtt_hostname = default")["mqtt_enabled"])

    def test_own_broker(self):
        _c = self.read(
            "[mqtt]\nmqtt_enabled = True\nmqtt_hostname = localhost\nmqtt_port = 1883\n"
            "mqtt_use_ssl = False\nmqtt_username = a\nmqtt_password = b\nmqtt_topic_prefix = sonde/"
        )
        self.assertEqual((_c["mqtt_hostname"], _c["mqtt_port"], _c["mqtt_use_ssl"]), ("localhost", 1883, False))
        self.assertEqual((_c["mqtt_username"], _c["mqtt_topic_prefix"]), ("a", "sonde/"))

    def test_broken_section_never_falls_back_to_builtin(self):
        self.assertFalse(self.read("[mqtt]\nmqtt_hostname = localhost")["mqtt_enabled"])

    def test_no_builtin_broker_means_off(self):
        self.assertFalse(self.read("", dict(self.BROKER, mqtt_hostname=""))["mqtt_enabled"])

    def test_example_config(self):
        with open(os.path.join(_HERE, "..", "station.cfg.example")) as _f:
            self.assertEqual(self.read(_f.read()), {"mqtt_enabled": True, **self.BROKER})


if __name__ == "__main__":
    unittest.main()
