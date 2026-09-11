# Contributing to OpenSquirrel

Contributions are welcome. Useful first contributions include testing goggles/firmware combinations, simplifying setup on a maintained Pi OS image, RTSP testing on the Zero 2 W, and improving documentation.

For bugs, include the Pi model, exact OS image and kernel, goggles and video-source models/firmware, output mode, viewer, cabling, and steps to reproduce. Include relevant service logs after removing credentials, addresses you consider private, and personal information. Never upload `settings.local.json` or a provisioned SD image.

Keep changes focused on simple video out. Discuss larger features, HDMI, and Pi 4/5 support in an issue before implementing them. Hardware compatibility needs a real test; do not infer it from a successful import or a similar processor.

Hardware changes should be tested from a clean boot with the exact Pi model,
OS image, goggles firmware, and viewer recorded. Confirm startup, video loss
and recovery, USB reconnect, and at least a 30-minute continuous run.

By contributing, you agree that your contribution can be distributed under the project's MIT license. Only contribute work you have permission to share.
