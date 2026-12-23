# radiosonde_auto_rx with full RS41 decoding

**This is a special version of [radiosonde_auto_rx](https://github.com/projecthorus/radiosonde_auto_rx).
It decodes everything that a Vaisala RS41 radiosonde transmits, not only position and weather,
and publishes it over MQTT.** Otherwise it works like the original: it scans for radiosondes with
an SDR receiver, decodes them and uploads them to SondeHub.

It is based on upstream version 1.9.1. It is not an official Project Horus release: please report problems
with it in this repository, not to the original authors.

## What is different

| | Original | This version |
|---|---|---|
| RS41 data | position, temperature, humidity, pressure, battery, some extras | also status and error flags, raw sensor counters, per-satellite data, timers, internal temperatures, serial numbers and versions, all calibration data |
| Raw RS41 frames | optional | in every RS41 MQTT message, so new fields can be decoded later |
| MQTT | off by default | on by default, to the broker of this version's maintainer |
| SondeHub, APRS, web interface, other sondes | | unchanged |

Message format: [auto_rx/RS41_FIELDS.md](auto_rx/RS41_FIELDS.md). The decoder is one Python file,
[rs41_fields.py](auto_rx/autorx/rs41_fields.py), which can also be used on its own to decode stored frames.

## Your data

> **Status: this release has no built-in broker address yet.** Nothing is sent over MQTT until you set your own
> broker. A later release will add the address, and then the following applies.

With `mqtt_hostname = default`, received telemetry is sent to the maintainer's broker, in addition to SondeHub:

* the same data as to SondeHub, including your callsign and antenna description
* your station position, if `upload_listener_position = True` (this is the default in the example configuration)
* raw RS41 frames and the fields decoded from them

To turn it off, set `mqtt_enabled = False` in the `[mqtt]` section of `station.cfg`. If your `station.cfg` has no
`[mqtt]` section, MQTT is **on**. To use your own broker, set `mqtt_hostname` and the other settings there.

## Getting started

Build the Docker image:

```bash
git clone https://github.com/j0uni/radiosonde_auto_rx_rs41.git
cd radiosonde_auto_rx_rs41
docker build -t radiosonde_auto_rx_rs41 .
```

Copy `auto_rx/station.cfg.example` to `station.cfg`, set your callsign and location, and start it:

```bash
docker run -d --name radiosonde_auto_rx --restart unless-stopped \
  --device=/dev/bus/usb --network=host \
  -v "$PWD/station.cfg:/opt/auto_rx/station.cfg:ro" \
  -v "$PWD/log:/opt/auto_rx/log" \
  radiosonde_auto_rx_rs41
```

The web interface is at http://localhost:5000. An existing `station.cfg` from the original works as it is.
Installing without Docker, SDR setup and all other settings are described in the
[upstream wiki](https://github.com/projecthorus/radiosonde_auto_rx/wiki); clone this repository instead of the original.

## Limits

* RS41 frames without a GPS position (for example before launch) and encrypted RS41-SGM sondes are not published.
* The meaning of some RS41 fields is reverse-engineered. Unconfirmed ones are passed on as raw numbers.

## Licence and credits

GPLv3, like the original. radiosonde_auto_rx is by Mark Jessop, Michaela Wheeler and contributors, and is built on the
[RS demodulators](https://github.com/rs1729/RS) by rs1729. RS41 field layouts were checked against
[RS41_Decoding](https://github.com/bazjo/RS41_Decoding) and [ra-firmware](https://github.com/einergehtnochrein/ra-firmware).

---

# Original README

![auto_rx logo](autorx.png)
# Automatic Radiosonde Receiver Utilities

**Please refer to the [auto_rx wiki](https://github.com/projecthorus/radiosonde_auto_rx/wiki) for the latest information.**

This project is built around [rs1729's RS](https://github.com/rs1729/RS) demodulators, and provides a set of utilities ('auto_rx') to allow automatic reception and uploading of [Radiosonde](https://en.wikipedia.org/wiki/Radiosonde) positions to multiple services, including:

* The [SondeHub Radiosonde Tracker](https://tracker.sondehub.org) - a tracking website specifically designed for tracking radiosondes!
* APRS-IS, for display on sites such as [radiosondy.info](https://radiosondy.info). (Note that aprs.fi now blocks radiosonde traffic.)
* [ChaseMapper](https://github.com/projecthorus/chasemapper) for mobile
  radiosonde chasing.

Auto-RX's [Web Interface](https://github.com/projecthorus/radiosonde_auto_rx/wiki/Web-Interface-Guide) provides a way of seeing the live status of your station, and also a means of reviewing and analysing previous radiosonde flights. Collected meteorological data can be plotted in the common 'Skew-T' format.

### Radiosonde Support Matrix

Manufacturer | Model | Position | Temperature | Humidity | Pressure | XDATA
-------------|-------|----------|-------------|----------|----------|------
Vaisala | RS92-SGP/NGP | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark:
Vaisala | RS41-SG/SGP/SGM | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: (for -SGP) | :heavy_check_mark:
Graw | DFM06/09/17 | :heavy_check_mark: | :heavy_check_mark: | :x: | :x: | :heavy_check_mark:
Meteomodem | M10 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | Not Sent | :x:
Meteomodem | M20 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: (For some models) | :x:
Intermet Systems | iMet-4 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark:
Intermet Systems | iMet-54 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | Not Sent | :x:
Lockheed Martin | LMS6-400/1680 | :heavy_check_mark: | :x: | :x: | :x: | Not Sent
Meisei | iMS-100 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :x: | Not Sent
Meisei | RS11G | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :x: | Not Sent
Meteo-Radiy | MRZ-H1 (400 MHz) | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :x: | Not Sent
Meteosis | MTS01 | :heavy_check_mark: | :heavy_check_mark: | :x: | :x: | Not Sent
Changfeng | CF-06 | :heavy_check_mark: | :x: | :x: | :x: | Not Sent
Changwang | GTH-6 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | Not Sent
Meteolabor | SRS-C50 | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :heavy_check_mark: | :x:

Support for other radiosondes may be added as required - please send us sondes to test with! If you have any information about telemetry formats, we'd love to hear from you (see our contact details below).

Improvements from the upstream RS codebase will be merged into this codebase when/where appropriate. A big thanks to rs1729 for continuing to develop and improve these decoders, and working with us to make auto_rx decode *all* the radiosondes!

### Updates

**This software is under regular development. Please [update regularly](https://github.com/projecthorus/radiosonde_auto_rx/wiki/Performing-Updates) to get bug-fixes and improvements!**

Please consider joining the Google Group to receive updates on new software features:
https://groups.google.com/forum/#!forum/radiosonde_auto_rx

We also have a channel in the SondeHub Discord server: https://sondehub.org/go/discord

## Presentations
* Linux.conf.au 2019 - https://www.youtube.com/watch?v=YBy-bXEWZeM
* UKHAS Conference 2019 - [Presented via Skype](https://youtu.be/azDJmMywBgw?t=643) which had some audio issues at the start. Slides [here](https://rfhead.net/sondes/auto_rx_presentation_UKHAS2019.pdf).

## Contacts
* [Mark Jessop](https://github.com/darksidelemm) - vk5qi@rfhead.net
* [Michaela Wheeler](https://github.com/TheSkorm) - radiosonde@michaela.lgbt

## Licensing Information
All software within this repository is licensed under the GNU General Public License v3. Refer to the LICENSE file for the full license text.

Radiosonde telemetry data captured via this software and uploaded into the [Sondehub](https://sondehub.org/) Database system is licensed under [Creative Commons BY-SA v2.0](https://creativecommons.org/licenses/by-sa/2.0/). 
Telemetry data uploaded into the APRS-IS network is generally considered to be released into the public domain. 

By uploading data into these systems (by enabling the relevant uploaders within the `station.cfg` file) you as the user agree for your data to be made available under these licenses. Note that uploading to Sondehub is enabled by default. 