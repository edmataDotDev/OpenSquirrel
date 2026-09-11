# Validation status

The USB capture path has run successfully on a Raspberry Pi Zero 2 W. The
recorded live stream was H.264 High
Profile, 1920×1080, at approximately 30 pictures per second. USB reconnect and
raw TCP client reconnect both recovered at a fresh random-access frame.

The current source differs from that hardware run in three areas: it builds
the recorded `00:88` request dynamically and sends it at 1 Hz, exposes RTSP,
and targets the current Raspberry Pi OS Lite 32-bit image. Those changes still
need one complete fresh-card hardware run before a stable release.

Local checks cover DUML known-vector construction, sequence rollover, CRC
rejection, 32-bit LogicLink lengths, fragmented transport and H.264 input,
RTSP decoding, TCP backpressure, and reconnects. They passed on Ubuntu 24.04
with Python 3.12, GStreamer 1.24.2, and FFmpeg 6.1.1.

Before a stable release, verify on the Pi:

1. first boot, Wi-Fi, and SSH across a reboot;
2. automatic service startup and USB enumeration;
3. continuous `00:88` transmission at 1 Hz;
4. RTSP playback, viewer reconnect, and goggles reconnect;
5. a 30-minute run while monitoring memory, USB errors, Wi-Fi, and power;
6. the same path on a maintained Raspberry Pi OS Lite image.
