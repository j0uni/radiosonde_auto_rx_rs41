#!/usr/bin/env python
#
#   radiosonde_auto_rx - RS41 full field decoder
#
#   Decodes every known field of a RS41 frame from the raw (error corrected, de-whitened)
#   frame that 'rs41mod --json_raw' provides. Nothing here talks to hardware or the network.
#
#   Released under GNU GPL v3 or later
#
#   Field layout references (checked 2026-12-23):
#     demod/mod/rs41mod.c in this repository (rs1729 / zilog80)
#     https://github.com/bazjo/RS41_Decoding
#     https://github.com/einergehtnochrein/ra-firmware (src/rs41/rs41private.h)
#
#   Values whose meaning or scale is not confirmed are passed on as raw integers,
#   with a name ending in _raw.
#
import base64
import math
import struct
import time
from collections import OrderedDict

SCHEMA_VERSION = 1

FIRST_BLOCK = 0x39
FRAGMENT_SIZE = 16
FRAGMENT_COUNT = 51
RUNTIME_FRAGMENT = 0x32  # The only calibration fragment that changes in flight.

# Block ID and length pairs we know. Used to step over a block with a bad CRC.
KNOWN_BLOCKS = {
    0x7928, 0x7A2A, 0x7B15, 0x7C1E, 0x7D59, 0x7F1B, 0x80A7, 0x8226, 0x8329, 0x960A,
}

ERROR_FLAGS = [
    "low_battery_capacity",
    "no_parameter_setup",
    "tx_init_failure",
    "not_in_tx_state",
    "no_addon_sensor_data",
    "flash_error",
    "ptu_failure",
    "gps_init_failure",
    "invalid_gps_messages",
    "missing_gps_messages",
    "t_self_check_failure",
    "u_self_check_failure",
    "low_regen_temperature",
    "pressure_module_not_detected",
    "t_tu_u_check_failed",
]

# Calibration area: (name, offset, struct format). 's' formats are ASCII text.
CONFIG_FIELDS = [
    ("tx_frequency_raw", 0x002, "H"),
    ("startup_tx_power", 0x004, "B"),
    ("option_flags", 0x007, "H"),
    ("serial", 0x00D, "8s"),
    ("firmware_version", 0x015, "I"),
    ("min_height_for_flight_m", 0x019, "H"),
    ("low_battery_threshold_raw", 0x01B, "B"),
    ("nfc_detector_threshold_raw", 0x01C, "B"),
    ("reference_temperature_target_c", 0x021, "b"),
    ("low_battery_capacity_threshold_raw", 0x022, "B"),
    ("flight_kill_frames", 0x027, "h"),
    ("burst_kill_enabled", 0x02B, "B"),
    ("fresh_battery_capacity_mwh", 0x02E, "H"),
    ("xdata_allowed", 0x032, "B"),
    ("gps_hw_version_high", 0x033, "H"),
    ("gps_hw_version_low", 0x035, "H"),
    ("gps_sw_version", 0x037, "H"),
    ("gps_sw_build", 0x039, "H"),
    ("gps_config_errors", 0x03B, "B"),
    ("radio_version_code", 0x03C, "B"),
    ("test_mode_enabled", 0x1EE, "B"),
    ("tx_enabled", 0x1EF, "B"),
    ("launch_site_pressure_hpa", 0x210, "2f"),
    ("sonde_model", 0x218, "10s"),
    ("mainboard_type", 0x222, "10s"),
    ("mainboard_serial", 0x22C, "9s"),
    ("pressure_sensor_serial", 0x243, "8s"),
    ("xdata_uart_baud_code", 0x253, "B"),
    ("cpu_temp_sensor_voltage_25c", 0x255, "f"),
    ("burst_kill_frames", 0x316, "h"),
]

COEFFICIENT_FIELDS = [
    ("ref_resistor_low_ohm", 0x03D, "f"),
    ("ref_resistor_high_ohm", 0x041, "f"),
    ("ref_capacitance_low_pf", 0x045, "f"),
    ("ref_capacitance_high_pf", 0x049, "f"),
    ("taylor_t", 0x04D, "3f"),
    ("cal_t", 0x059, "f"),
    ("poly_t", 0x05D, "6f"),
    ("cal_u", 0x075, "2f"),
    ("matrix_u", 0x07D, "42f"),
    ("taylor_tu", 0x125, "3f"),
    ("cal_tu", 0x131, "f"),
    ("poly_trh", 0x135, "6f"),
    ("matrix_p", 0x25E, "18f"),
    ("vector_bp", 0x2A6, "3f"),
    ("matrix_bt", 0x2BA, "12f"),
]

RUNTIME_FIELDS = [
    ("kill_countdown_frames", 0x320, "h"),
    ("launch_altitude_m", 0x322, "h"),
    ("flight_start_height_m", 0x324, "H"),
    ("last_tx_power", 0x326, "B"),
    ("software_resets", 0x327, "B"),
    ("cpu_temperature_c", 0x328, "b"),
    ("radio_temperature_c", 0x329, "b"),
    ("remaining_battery_capacity_raw", 0x32A, "H"),
    ("gps_packets_discarded", 0x32C, "B"),
    ("gps_packets_missing", 0x32D, "B"),
]


def crc16(data):
    """ CRC16-CCITT (poly 0x1021, initial value 0xFFFF), as used for each RS41 block. """
    _crc = 0xFFFF
    for _byte in data:
        _crc ^= _byte << 8
        for _ in range(8):
            _crc = ((_crc << 1) ^ 0x1021 if _crc & 0x8000 else _crc << 1) & 0xFFFF
    return _crc


def _u24(data, pos):
    return data[pos] | data[pos + 1] << 8 | data[pos + 2] << 16


def _i24(data, pos):
    _value = _u24(data, pos)
    return _value - 0x1000000 if _value & 0x800000 else _value


def _clean(value):
    """ JSON has no NaN or infinity. Floats are single precision: 7 digits are enough. """
    if isinstance(value, float):
        return float("%.7g" % value) if math.isfinite(value) else None
    if isinstance(value, bytes):
        _text = value.split(b"\x00")[0]
        return "".join(chr(_c) for _c in _text if 0x20 <= _c < 0x7F).strip()
    return value


def split_blocks(frame):
    """ Split a frame into its blocks.

    Returns:
        list of (id, length, payload, crc_ok). Stops where the structure is no longer known.
    """
    _blocks = []
    _pos = FIRST_BLOCK
    while _pos + 4 <= len(frame):
        _id, _len = frame[_pos], frame[_pos + 1]
        _end = _pos + 2 + _len
        if _end + 2 > len(frame):
            break
        _payload = frame[_pos + 2 : _end]
        _ok = crc16(_payload) == (frame[_end] | frame[_end + 1] << 8)
        if not _ok and (_id << 8 | _len) not in KNOWN_BLOCKS:
            # The length itself may be damaged, so we cannot find the next block.
            break
        _blocks.append((_id, _len, _payload, _ok))
        _pos = _end + 2
    return _blocks


def decode_status(p):
    (_frame, _serial, _batt, _flags2, _flags, _crypto, _tref, _errors, _pwm, _txp, _max, _idx,) = \
        struct.unpack_from("<H8sBHHBbHHBBB", p)
    return {
        "frame": _frame,
        "serial": _clean(_serial),
        "battery_v": _batt / 10.0,
        "flags": _flags,
        "flags2": _flags2,
        "flight_mode": bool(_flags & 1),
        "descending": bool(_flags & 2),
        "battery_low": bool(_flags & 0x1000),
        "crypto_mode": _crypto,
        "reference_temperature_c": _tref,
        "error_flags": _errors,
        "errors": [_n for _i, _n in enumerate(ERROR_FLAGS) if _errors >> _i & 1],
        "humidity_heater_pwm": _pwm,
        "tx_power_setting": _txp,
        "highest_subframe": _max,
        "subframe": _idx,
    }


def decode_meas(p):
    """ 7A2A and the short 7F1B (no pressure): 24 bit counters as main, ref1, ref2. """
    _names = ["temperature", "humidity", "humidity_temperature", "pressure"]
    _output = {}
    for _i in range(min(4, len(p) // 9)):
        _output[_names[_i]] = [_u24(p, _i * 9 + _k * 3) for _k in range(3)]
    if len(p) >= 42:
        _output["pressure_sensor_temperature_c"] = struct.unpack_from("<h", p, 38)[0] / 100.0
    return _output


def _ecef(p):
    _v = struct.unpack_from("<3i3h", p)
    return {
        "ecef_position_m": [_x / 100.0 for _x in _v[:3]],
        "ecef_velocity_mps": [_x / 100.0 for _x in _v[3:]],
    }


def decode_gps_position(p):
    _output = _ecef(p)
    _output["sats_used"] = p[18]
    _output["speed_accuracy_mps"] = p[19] / 10.0 if p[19] != 0xFF else None
    _output["pdop"] = p[20] / 10.0 if p[20] != 0xFF else None
    return _output


def decode_gps_info(p):
    """ Week, time of week, and 12 satellite slots. Unused slots are None (order matters for 7D59). """
    _week, _tow = struct.unpack_from("<HI", p)
    _slots = []
    for _i in range(12):
        _prn, _quality = p[6 + 2 * _i], p[7 + 2 * _i]
        if _prn in (0x00, 0xFF):
            _slots.append(None)
            continue
        _cno = _quality & 0x1F
        _slots.append(
            {
                "prn": _prn,
                "quality": _quality >> 5,
                # 0: below 20 dBHz, 51: above 50 dBHz (u-blox 6 RXM-RAW).
                "cno_dbhz": _cno + 20 if _cno else 0,
            }
        )
    return {"week": _week, "time_of_week_ms": _tow}, _slots


def decode_gps_raw(p):
    _min, _jam = struct.unpack_from("<IB", p)
    _slots = [
        {
            "pseudorange_delta_raw": struct.unpack_from("<I", p, 5 + 7 * _i)[0],
            "doppler_raw": _i24(p, 9 + 7 * _i),
        }
        for _i in range(12)
    ]
    return {"min_pseudorange_m": _min, "monitor_raw": _jam}, _slots


def decode_gnss_position(p):
    _output = _ecef(p)
    _year, _month, _day, _hour, _min, _sec, _hund = struct.unpack_from("<H6B", p, 18)
    _output["utc"] = "%04d-%02d-%02dT%02d:%02d:%02d.%02dZ" % (
        _year, _month, _day, _hour, _min, _sec, _hund if _hund < 100 else 0,
    )
    _output["reserved_hex"] = p[26:].hex()
    return _output


def decode_gnss_sats(p):
    """ A 168 bit satellite map, then a 4 bit status for each satellite in the map. """
    _ids = [_i for _i in range(168) if p[4 + _i // 8] >> (_i % 8) & 1]
    _status = [_n for _b in p[25:41] for _n in (_b & 0xF, _b >> 4)]
    _sats = []
    for _i, _id in enumerate(_ids):
        if _id < 32:
            _name = "G%02d" % (_id + 1)
        elif _id < 68:
            _name = "E%02d" % (_id - 31)
        else:
            _name = "?%d" % (_id + 1)
        _sats.append({"sv": _name, "status_raw": _status[_i] if _i < len(_status) else None})
    return {"sats": _sats, "reserved_hex": p[:4].hex()}


class RS41FieldDecoder(object):
    """ Decode raw RS41 frames, and collect each sonde's calibration data over several frames.

    Not thread safe: use one instance from one thread.
    """

    def __init__(self, calibration_interval=3600, max_sondes=50, clock=time.monotonic):
        """
        Args:
            calibration_interval: Seconds between repeats of the full calibration data of a sonde.
            max_sondes: Calibration data is kept for this many most recently heard sondes.
        """
        self.calibration_interval = calibration_interval
        self.max_sondes = max_sondes
        self.clock = clock
        self.sondes = OrderedDict()

    def decode(self, frame):
        """ Decode one frame.

        Args:
            frame (bytes or hex str): Frame as provided in the 'rawfrm' field of rs41mod.

        Returns:
            dict, or None if the frame has no valid status block (so we cannot tell which sonde it is).
        """
        if isinstance(frame, str):
            frame = bytes.fromhex(frame)

        _output = {"schema": SCHEMA_VERSION, "blocks": []}
        _sat_info = _sat_raw = None
        _status = None

        for _id, _len, _payload, _ok in split_blocks(frame):
            _pck = _id << 8 | _len
            _block = {"id": "%04X" % _pck, "crc_ok": _ok}
            _output["blocks"].append(_block)
            if not _ok:
                continue

            if _pck == 0x7928:
                if _status is None:
                    _status = decode_status(_payload)
                    _output["status"] = _status
                    _sonde = self._store_fragment(_status, _payload[24:40])
            elif _pck in (0x7A2A, 0x7F1B):
                _output["meas"] = decode_meas(_payload)
            elif _pck == 0x7B15:
                _output.setdefault("gps", {}).update(decode_gps_position(_payload))
            elif _pck == 0x7C1E:
                _info, _sat_info = decode_gps_info(_payload)
                _output.setdefault("gps", {}).update(_info)
            elif _pck == 0x7D59:
                _info, _sat_raw = decode_gps_raw(_payload)
                _output.setdefault("gps", {}).update(_info)
            elif _pck == 0x8226:
                _output.setdefault("gnss", {}).update(decode_gnss_position(_payload))
            elif _pck == 0x8329:
                _gnss = _output.setdefault("gnss", {})
                _sats = decode_gnss_sats(_payload)
                _gnss["sats"] = _sats["sats"]
                _gnss["sats_reserved_hex"] = _sats["reserved_hex"]
            elif _id == 0x7E:
                # First byte is a sequence/instrument byte, the rest is ASCII.
                _output.setdefault("xdata", []).append(_clean(_payload[1:]))
                _block["data"] = _payload.hex()
            elif _id != 0x76:
                # 76 is padding. Anything else is not understood yet, or encrypted.
                _block["data"] = _payload.hex()

        if _status is None:
            return None

        if _sat_info is not None:
            # The raw measurements have no satellite numbers of their own.
            _output["gps_sats"] = [
                dict(_s, **(_sat_raw[_i] if _sat_raw else {}))
                for _i, _s in enumerate(_sat_info)
                if _s is not None
            ]

        self._add_calibration(_output, _sonde)
        return _output

    def _store_fragment(self, status, data):
        _serial = status["serial"]
        _sonde = self.sondes.setdefault(
            _serial, {"fragments": {}, "runtime_frame": None, "sent": None}
        )
        self.sondes.move_to_end(_serial)
        while len(self.sondes) > self.max_sondes:
            self.sondes.popitem(last=False)

        _index = status["subframe"]
        if _index < FRAGMENT_COUNT:
            # Always keep the newest copy: fragment 0x32 changes during the flight.
            _sonde["fragments"][_index] = bytes(data)
            if _index == RUNTIME_FRAGMENT:
                _sonde["runtime_frame"] = status["frame"]
        return _sonde

    @staticmethod
    def _read_fields(fragments, fields):
        """ Read the fields for which all fragments have been received. """
        _output = {}
        for _name, _offset, _format in fields:
            _size = struct.calcsize("<" + _format)
            _first = _offset // FRAGMENT_SIZE
            _last = (_offset + _size - 1) // FRAGMENT_SIZE
            if any(_i not in fragments for _i in range(_first, _last + 1)):
                continue
            _data = b"".join(fragments[_i] for _i in range(_first, _last + 1))
            _values = struct.unpack_from("<" + _format, _data, _offset - _first * FRAGMENT_SIZE)
            _values = [_clean(_v) for _v in _values]
            _output[_name] = _values[0] if len(_values) == 1 else _values
        return _output

    def _add_calibration(self, output, sonde):
        _fragments = sonde["fragments"]

        _config = self._read_fields(_fragments, CONFIG_FIELDS)
        if _config:
            output["config"] = _config

        if RUNTIME_FRAGMENT in _fragments:
            output["runtime"] = self._read_fields(_fragments, RUNTIME_FIELDS)
            # Sent about once per 51 frames: tell how old the values are.
            output["runtime"]["received_in_frame"] = sonde["runtime_frame"]

        output["calibration_fragments"] = len(_fragments)
        if len(_fragments) < FRAGMENT_COUNT:
            return
        _now = self.clock()
        if sonde["sent"] is not None and _now - sonde["sent"] < self.calibration_interval:
            return
        _data = b"".join(_fragments[_i] for _i in range(FRAGMENT_COUNT))
        # The checksum covers everything except the changing last fragment.
        if crc16(_data[2 : RUNTIME_FRAGMENT * FRAGMENT_SIZE]) != (_data[0] | _data[1] << 8):
            return
        sonde["sent"] = _now
        output["calibration"] = {
            "data": base64.b64encode(_data).decode(),
            "coefficients": self._read_fields(_fragments, COEFFICIENT_FIELDS),
        }
