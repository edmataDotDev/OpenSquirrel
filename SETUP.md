# OpenSquirrel setup

This guide targets a Raspberry Pi Zero 2 W, compatible DJI goggles providing
H.264 over USB, and one network viewer. OpenSquirrel does not use the Pi's HDMI
output yet.

## What you need

- Raspberry Pi Zero 2 W and an 8 GB or larger microSD card
- stable 5 V power connected to **PWR IN**
- a data-capable cable between the goggles and the Pi port labelled **USB**
- a 2.4 GHz Wi-Fi network

## 1. Install Raspberry Pi OS

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) and select:

1. **Raspberry Pi Zero 2 W** as the device;
2. **Raspberry Pi OS (other) → Raspberry Pi OS Lite (32-bit)** as the OS;
3. your microSD card as storage.

In Imager's OS customisation, set a hostname such as `opensquirrel`, create a
user and password, configure Wi-Fi and its country, and enable SSH. Write and
verify the card.

The preferred image is the current Raspberry Pi OS Lite 32-bit release. The
receiver does not depend on an old pinned image. A previous Trixie test ran the
parser and exposed the required GStreamer components successfully; the current
clean setup still needs an end-to-end Zero 2 W validation.

Boot the Pi with the goggles disconnected, then connect from another computer:

```bash
ssh YOUR_USER@opensquirrel.local
```

If `.local` does not resolve, find the Pi's address in your router's DHCP
leases. Reboot once and make sure SSH reconnects before continuing.

## 2. Copy and install OpenSquirrel

From the OpenSquirrel directory on your computer:

```bash
scp -r src scripts config YOUR_USER@opensquirrel.local:~/opensquirrel/
ssh YOUR_USER@opensquirrel.local
cd ~/opensquirrel
sudo bash scripts/install.sh
sudo reboot
```

The installer downloads the required GStreamer packages, copies the runtime
to `/opt/opensquirrel`, enables `opensquirrel.service`, and configures the Pi's
USB controller for peripheral mode. It saves the original boot configuration
as `config.txt.before-opensquirrel`.

After reboot:

```bash
sudo systemctl status opensquirrel --no-pager
sudo bash ~/opensquirrel/scripts/probe-pi.sh
```

## 3. Connect the goggles

The goggles are the USB host and the Pi is the USB device. Use the Pi port
labelled **USB** and a normal data cable. Do not use a host-mode OTG adapter or
a charge-only cable. Keep the Pi powered separately through **PWR IN**.

OpenSquirrel sends the recorded DJI Fly `00:88` video-open request once per
second while the USB interface is active. Video arrives as H.264 on LogicLink
channel `0x574a`.

## 4. Watch the stream

In VLC, open:

```text
rtsp://opensquirrel.local:8554/video
```

Use RTSP over TCP in VLC's input settings if necessary. With FFplay:

```bash
ffplay -rtsp_transport tcp -fflags nobuffer -flags low_delay \
  rtsp://opensquirrel.local:8554/video
```

The first release supports one viewer and H.264. It waits for SPS/PPS and a
fresh IDR before starting. The RTSP endpoint has no login or encryption, so
keep it on a trusted LAN and do not expose it to the internet.

## Raw TCP output

Edit `/etc/default/opensquirrel`, set `OPENSQUIRREL_OUTPUT=tcp`, and restart:

```bash
sudo systemctl restart opensquirrel
ffplay -fflags nobuffer -flags low_delay -framerate 30 -f h264 \
  tcp://opensquirrel.local:5600
```

RTSP and raw TCP are alternative output modes. Other settings are documented
in `/etc/default/opensquirrel`.

## Troubleshooting

```bash
journalctl -u opensquirrel -b -n 100 --no-pager
ls /sys/class/udc
vcgencmd get_throttled
```

- No SSH: recheck Imager's username, Wi-Fi, country, and SSH settings.
- No USB device controller: reboot after installation and inspect the active
  `config.txt` for `dtoverlay=dwc2,dr_mode=peripheral`.
- No FunctionFS `ENABLE`: check the cable, ports, and goggles power.
- USB enabled but no picture: keep the video source active, wait for a
  keyframe, and check the journal for `First video payload received`.
- RTSP fails: use TCP transport in the viewer and test the raw TCP output.

To remove OpenSquirrel:

```bash
sudo bash ~/opensquirrel/scripts/uninstall.sh
```

This removes the application, service, and settings. It leaves the DWC2 boot
setting in place.
