# RS41 fields in MQTT messages

One JSON object per received frame, in topic `<prefix><serial>`. It is the
[SondeHub telemetry format](https://github.com/projecthorus/sondehub-infra/wiki/SondeHub-Telemetry-Format)
with two additions for RS41 sondes:

* `raw`: the complete frame after error correction and de-whitening, base64.
* `rs41`: everything decoded from it, described here. Code: `autorx/rs41_fields.py`.

Groups are left out when their block was not received correctly. Names ending in `_raw` are
integers whose scale or meaning is not confirmed.

| Group | Content |
|---|---|
| `schema` | format version, now 1 |
| `blocks` | block ids in the frame and their CRC result; `data` (hex) for blocks that are not understood, and for xdata |
| `status` | battery, flight / descent flags, reference temperature, error flags (number and names), humidity heater PWM (0..1000), TX power (0..7) |
| `meas` | sensor counters, each as `[main, ref1, ref2]`; pressure sensor temperature |
| `gps` | older sondes: week, time of week, ECEF position and velocity, satellites used, accuracy, pDOP |
| `gps_sats` | older sondes: PRN, quality (0..7), C/N0 (0 = below 20, 51 = above 50 dBHz), pseudorange, Doppler |
| `gnss` | newer sondes: ECEF position and velocity, UTC, satellites (`G` GPS, `E` Galileo, `?` other systems) with a 4 bit status |
| `xdata` | text of each add-on instrument block |
| `config` | settings, serial numbers and versions; grows during the first 51 frames |
| `runtime` | kill timer, launch altitude, internal temperatures, resets; sent by the sonde every 51 frames, `received_in_frame` tells when |
| `calibration` | all 816 bytes (base64) and the coefficients; when complete, then once an hour |
| `calibration_fragments` | how many of the 51 fragments have been received |

Notes:

* References disagree on the scale of `pseudorange_delta_raw` (1/100 m or 1/256 m).
* Frames without a GPS time and position are not sent, because `rs41mod` gives no output for them.
* Encrypted RS41-SGM sondes are not sent.
