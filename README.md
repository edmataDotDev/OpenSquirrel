# OpenSquirrel

Simple, open-source video out for the Raspberry Pi.

I make SquirrelCast and SquirrelReceiver, paid apps with a lot of features. But I think that, at this point, just getting video out should not be gatekept anymore. OpenSquirrel is my way of making that basic functionality freely available for people to use, understand, and build on.

It starts small: connect compatible DJI goggles to a **Raspberry Pi Zero 2 W** and watch their H.264 video over the network. The first release adds **RTSP streaming**, with the original raw TCP output available as a fallback. No recording, overlays, account, or paid app is required.

This is an **early preview**. The USB-to-TCP path has recorded Zero 2 W hardware validation; the new RTSP output and cleaned-up setup still need a fresh-card hardware run. The original Pi Zero / Zero W are not yet validated.

**[Set up OpenSquirrel →](SETUP.md)**

Over time, I want OpenSquirrel to grow: support for the Pi 4 and Pi 5, video over HDMI, and more ways to get video where you need it. Those are plans, not features of this first version.

Community contributions are welcome, whether that means testing a goggles model, improving setup, fixing a bug, or helping build the next feature. See [CONTRIBUTING.md](CONTRIBUTING.md).

For protocol details, see [video trigger and framing](docs/PROTOCOL.md).

[MIT licensed](LICENSE). Independent community project; not affiliated with DJI or Raspberry Pi.
