# Device baselines

This directory holds one promoted run per profile, named
`pico2-v<major.minor>-<profile>.json`, with its conditions and an explanation
of the figures. `bench.py --promote` writes `bench-<timestamp>.json` here, and
promotion renames it.

The specification owns the pass criteria. This directory records measurements.

## Run conditions

Record alongside each promoted run:

- Board and part (Pico 2 W; BNO085 or BNO086).
- Bus and rate. One firmware image serves both buses; which bus each case runs
  on is described in [../README.md](../README.md). Each result records its bus.
- Wiring per [docs/usage-guide.md](../../../docs/usage-guide.md).
- SDK version, `PICO_BNO085_PROFILE`, and the pico-bno085 version the image
  was built from.

## Promotion

A release's baseline is its latest full run, one file per profile. A newer run
on the same release replaces it in place; earlier releases keep theirs. Rename
the promoted `bench-<timestamp>.json` to
`pico2-v<major.minor>-<profile>.json`.

`b-soak` is excluded from a default run because it takes an hour. A release
baseline includes it, so name it explicitly. A baseline's session bus is SPI,
so select it explicitly with the required `--bus` argument:

```sh
python3 examples/bench/bench.py --port "$RUN/bno-tty" --bus spi --promote --tests b-boot,b-rate,b-rv400,b-ts,b-rvphase,b-i2c100,b-girv,b-lat,b-heap,b-parity,b-reset,b-soak
```

Start a full run from a cold boot. `b-girv` leaves the gyro-integrated
rotation vector in the driver's desired-sensor table, and the driver
re-applies that table across a reset so the next run starts with GIRV enabled.
1000-3625 §5.4.1 says GIRV can reduce fusion-output rates. Its 100 Hz example
concerns Game Rotation Vector. Within one run, `b-rv400` precedes `b-girv`.

## Records

| File | Profile | Started (UTC) | Image |
|---|---|---|---|
| `pico2-v0.1-default.json` | default | 2026-11-03 22:24 | pico-bno085 0.1.1, `272549a`; hash not recorded |
| `pico2-v0.1-large.json` | large | 2026-11-03 23:27 | pico-bno085 0.1.1, `272549a`; bench image SHA-256 `7887a3f690653be8fc6b68158449f7a713f7c4c594e2843190c42ca53add57e1` |
| `pico2-v0.2-default.json` | default | 2026-12-11 14:37 | pico-bno085 0.2.0, `ac4e602`; bench image SHA-256 `090d3c844ed6b8ce9d1a5ddfc2810e40f7a25c2619c4cb0862544dc23afc8c21` |
| `pico2-v0.2-large.json` | large | 2026-12-11 15:40 | pico-bno085 0.2.0, `ac4e602`; bench image SHA-256 `fbb75f1b3c2a56f101a346dcfe796e6ea7eaedce1e5e1e4d0cf7b7aa4e701ca2` |
| `pico2-v0.3-default.json` | default | 2026-12-22 14:08 | pico-bno085 0.3.0, `b34f586`; bench image SHA-256 `01fb2cab800ed9a2ac2edb42579cf8d4d1bdb447a23d93872c180305d147a131` |
| `pico2-v0.3-large.json` | large | 2026-12-22 15:11 | pico-bno085 0.3.0, `b34f586`; bench image SHA-256 `c6cabbd0ac77ade8732686920c33925b554414fab3b5fd3b65e3de07e5da662b` |
| `pico2-v0.4-default.json` | default | 2026-12-23 08:19 | pico-bno085 0.4.0, `2787df0`; bench image SHA-256 `20608f3582945b0515ccbcf060149f4057e9ceb33ffad6576a456b1e6b7e7dd3` |
| `pico2-v0.4-large.json` | large | 2026-12-23 09:23 | pico-bno085 0.4.0, `2787df0`; bench image SHA-256 `054eeb221be2f45d96546138d764195b72f32ea2bd97ddc0b6881d5aae4c4814` |

Every run used a Pico 2 W with a BNO085, wired per the usage guide. The
session bus was SPI. Firmware used `CMAKE_BUILD_TYPE` Release, `PICO_PLATFORM`
rp2350-arm-s, Pico SDK 2.3.0, arm-none-eabi-gcc 14.2.1; started from a fresh
flash of the bench image; all twelve cases, `b-soak` for 3600 s. Every case
passed in every run. In `b-i2c100` sensor 0x01 delivered 126.9 Hz at the
100 Hz requested in every run; the gate passes it, and the cause is not
established.

`recovery_ms` in `b-reset` ends when `sensors_reenabled` rises. From 0.4.0 that
is the hub's confirmation of the sensor (OR-1); in earlier runs it is the queuing
of the request, so the two are not comparable.
