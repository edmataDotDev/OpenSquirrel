# Video trigger and framing

OpenSquirrel sends one request while the goggles' USB interface is enabled:

```text
command:  00:88
receiver: 0x3c
payload:  17 00 00 23 00 53 51 55 49 52 52 45 4c 02
```

The request layout was recorded from a DJI Fly session. DJI Fly uses `APP` in
the fixed-width name field; OpenSquirrel uses the eight ASCII bytes
`SQUIRREL`. The name is retained as device information and is not consulted by
the video gate. This is a V1 application-device registration rather than a
direct encoder command. OpenSquirrel sends it once per second for the duration
of the USB connection.

The payload fields used by the goggles are:

```text
17 00       operation: register/update a V1 application device
00          add action
23          device type 3, subtype 2
00          reserved
53 51 55 49 52 52 45 4c
            eight-byte device identity: "SQUIRREL"
02          host ID 2
```

The DUML sender `0x02` becomes logical peer `mobile:0`. The registration is
handled by `dji_sys` at `glass:1`, which creates or refreshes a virtual V1
device record for that peer and type.

That record drives the video state indirectly:

```text
00:88 / operation 0x17
  -> V1 mobile:0 device added or refreshed
  -> online notification for device type 3, subtype 2
  -> DJI Fly connected flag = true
  -> app-liveview controller (also requires SDR ready)
  -> attach to the encoded app-liveview MDC channel
  -> forward H.264 through LogicLink channel 0x574a
```

The physical AOA/LogicLink connection must already exist. The registration
does not create the USB video socket or configure the encoder by itself; it
satisfies the application-online half of the app-liveview state machine.

On first registration, the goggles start a one-second liveness monitor with
five retries. Their normal protocol sends `00:88` operation `0x19` pings back
to the registered peer. A full DJI Fly client answers those pings. OpenSquirrel
does not implement that wider registration exchange, so its repeated `0x17`
registration refreshes the retry counter before it expires. If the record
times out, the goggles publish an offline notification and stop app liveview.

For reference, the ping request body is `19 00`. Current Goggles 3 application
code answers with a DUML response using the same sequence and command,
sender/receiver swapped, response flag `0x80`, and body `1a 00 00 00`.
OpenSquirrel does not need this response while it continues refreshing the
registration at 1 Hz.

The command is rebuilt for every send. Its 16-bit DUML sequence increments in
little-endian order and wraps at 65535. The builder recalculates the DUML
header CRC-8 and packet CRC-16 each time. There is no fixed captured sequence.

The inner packet is ordinary DJI DUML v1 framing:

```text
55 | length/version | header CRC-8 | sender | receiver | sequence
   | flags | command set | command | payload | packet CRC-16
```

For the goggles' mobile USB connection, that packet is carried in an
eight-byte DJI HP/LogicLink wrapper:

```text
55 cc | channel 0x5749 LE | payload length u32 LE | DUML packet
```

The DUML format is common across DJI products. The `55 cc` HP/LogicLink
wrapper and channel numbers are specific to DJI's mobile USB transport, so the
complete wire packet should not be described as plain or universally standard
DUML.

The captured request had two bytes after the declared wrapper payload. They
were outside an already valid DUML packet and are not a wrapper checksum. The
firmware parser consumes exactly the declared wrapper length. OpenSquirrel
does not emit those trailing bytes.

Incoming channel `0x574a` contains Annex-B H.264. OpenSquirrel parses the
LogicLink stream, selects that channel, reconstructs complete H.264 access
units, and starts clients at SPS/PPS plus an IDR frame.

The relevant Goggles 3 firmware path is:

- `sys_event_notifier_inquiry`, operation `0x17`
- `device_sm_v1_connect`
- `sys_host_task_sm_add` and `sys_host_recover_retry_times`
- `app_dji_fly_state_listener`
- `app_liveview_sm_controller`
- `zv900_sm_app_liveview_on`
- `mdc_receive_callback` → `usbsocket_send(0x574a)`
