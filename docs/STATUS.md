# Status

Updated: 2026-11-30, version 1.3.0 (source). The published installer is still the Windows `ShramkoGogglesLink-Setup-1.2.0.exe`.

## In short

**Works today on DJI Goggles 3 (Windows, verified live):** the PC screen shows inside the goggles over the USB cable, 1080p, about 100 frames per second on a graphics-card encoder (60 on the processor), with head tracking forwarded to opentrack. One file, `ShramkoGogglesLink-Setup-1.2.0.exe`, does everything and needs nothing else installed.

- Download (e-mail gate): https://drony-bydgoszcz.flyreelstudio.eu/en/dji-goggles/
- 35 s demo: https://youtu.be/kaMC9F0RkKg

**macOS (1.3.0, written, not yet verified on a Mac):** the same program runs from source on macOS. See [the macOS section below](#macos-13-written-not-yet-live-tested) for exactly what is and is not proven.

**DJI Goggles Integra / Goggles 2:** the path is designed (see [ARCHITECTURE.md](ARCHITECTURE.md)) but not built or tested yet.

## Why 1.2.0 exists

1.1.0 passed every PC state we could think of and still showed its owner one line, `Waiting for the goggles...`, and nothing else - on two computers. The program was right: Windows did not see the goggles at all. It was useless anyway, because it did not say so and did not say why.

The cause was read out of the goggles' own logs (kernel log and boot log of each start, `/blackbox/system/kmsg.log*`, `lk_log_*`), not guessed:

| Time that night | What the goggles did | What the PC saw |
|---|---|---|
| 02:41 | switched on with no cable in (`vbus: 0`); 13 s later their USB-C port went into host role - the mode for a phone | nothing |
| 02:45, 02:52 | cable plugged into a PC; the port stayed in host role | nothing |
| 02:53 - 03:03 | nobody wore them: deep sleep for exactly 10 minutes | nothing |
| 03:03 | woke up by timer, switched themselves off and, having USB power, restarted into charging mode | all USB interfaces, but no answer to any command |
| 03:05 | switched on by the power button with the cable in: port in device role | goggles; 1.1.0 went on to the picture by itself |

Checked afterwards on purpose: with the port forced into host role while the cable to the PC was connected, the goggles did not return to device role by themselves in 75 seconds.

What 1.2.0 does about it:

- After 12 seconds without goggles it says what the PC sees right now (no DJI device at all; a DJI device that is not goggles, by name; a USB device Windows could not identify, which means cable or port; whether these goggles worked on this PC before) and what to do, in the order of likelihood. Then one line every minute. Everything goes to the log too.
- A USB device that appears while it waits and is not the goggles is named at once.
- Goggles that are on USB but silent (switched off, charging) no longer end the program after a while: it explains and keeps waiting.
- It no longer mistakes a DJI drone on another port for the goggles: DJI gives the same USB id (2CA3:0020) to several products, so the device is picked by the name it reports (`Goggles3-...`).
- Right after plugging in it waits for Windows to finish attaching the interfaces before it decides that a driver is missing.
- The version is in the file name, in the file properties, in the window title and in the first line. The file has its own icon.

1.1.0 (same day) fixed three other-PC failures of 1.0, each reproduced first: an open DJI Assistant 2 that keeps the goggles to itself; DJI's renamed USB driver (`libusb0_device.dll` since August 2023); no NVIDIA card. It also removed the need for any DJI software (Windows' own WinUSB driver is bound on the first run, one Windows confirmation).

## Tested 2026-11-29, version 1.2.0

The file that is published: `ShramkoGogglesLink-Setup-1.2.0.exe`. Every row ended with the goggles' own report of frames on their display (the `READY` line is printed only then). PC: Windows 10 22H2, RTX 4090; goggles: DJI Goggles 3, firmware 01.00.1400.

| What | Result |
|---|---|
| Goggles in stock mode (freshly restarted), new DJI driver 5.0.0.7 (`libusb0_device`) | READY in 23 s, 942 frames shown in the next 10 s |
| Goggles taken off USB for 40 s while streaming (their port switched off from inside the goggles) | "connection ended", the explanation after 12 s, picture back by itself 56 s after the port went off |
| Goggles restarted while streaming (as switched off and on with the window open) | picture back by itself in 34 s |
| Program started first, goggles invisible for 60 s (port in host role, as when they are switched on before the cable) | explanation after 12 s, picture as soon as the goggles appeared |
| Encoder forced to the processor (`--encoder=libx264`) | READY, 60 fps, 0 frames dropped by the goggles |
| Picture itself: `scripts/roundtrip_frame.py` sends test frames and reads the decoded picture back from the goggles | NVIDIA (1 slice) and x264 (17 slices) both come back complete and correct |

Tested on 1.1.0 the same day and **not repeated on 1.2.0** (they need administrator rights on the test PC to swap drivers): old DJI driver 4.8.13 (`libusb0_dji`); no DJI driver at all, WinUSB bound by the program; WinUSB already on the interface; DJI Assistant 2 open; `--restore-usb`; a temp folder with non-English letters; the SELinux address search. In 1.2.0 these branches are the same code, with one addition: before deciding that a driver is missing the program now waits about 6 seconds for Windows to finish attaching the goggles (that wait is checked in the simulation, not on hardware).

The messages for states that cannot be produced on a desk are checked with made-up USB pictures: `python scripts/simulate_waiting.py` (nothing on USB, a device Windows cannot identify, a drone instead of goggles, goggles charging and silent, goggles appearing late, no driver, interfaces not attached yet).

## macOS (1.3, written, not yet live-tested)

Version 1.3.0 makes the one launcher run on macOS as well, from source (`python3 shramko_goggles_link.py`). Only the three machine-specific layers differ from the verified Windows path; the protocol, the DUML enable flow, the Annex-B splitting and the on-goggles deploy are the same code.

| Layer | Windows (verified) | macOS (1.3) |
|---|---|---|
| USB to the goggles | WinUSB / libusb0 via PnP, driver binding on first run | libusb directly (`brew install libusb`), no driver step |
| Screen capture | Desktop Duplication (ddagrab) / GDI | AVFoundation screen capture |
| Encoder | NVIDIA / AMD / Intel, then x264 | Apple VideoToolbox, then x264 |

What this means for trust:

- **The software encoder path (x264) is proven by equivalence.** The x264 settings are byte-for-byte the same on both operating systems, so the H.264 stream the goggles receive is identical to the one verified live on Windows (x264, 60 fps, 0 frames dropped by the goggles). The cross-platform loopback self-test (`python3 eyepiece-pc/selftest.py --source test`) passes on non-Windows: 1920×1080, one reference frame, no B-frames, keyframe flags matching IDRs, access-unit splitting intact.
- **VideoToolbox (Apple hardware) is written but unproven.** It has no `-aud` option, so the access unit delimiters the goggles need are inserted with the `h264_metadata` bitstream filter; `-bf 0` and `-max_ref_frames 1` request the no-B-frame / single-reference shape the decoder wants (`-max_ref_frames` needs FFmpeg 6.1+, which Homebrew's build is). Whether a real Mac's VideoToolbox honours all of that, and whether its `frame_num` width suits the goggles' decoder, has to be checked on live goggles with `scripts/roundtrip_frame.py`. If it is wrong, the launcher falls back to x264 by itself (same automatic blind-frame fallback as the AMD/Intel encoders on Windows).
- **USB over libusb.** The non-Windows libusb path already existed for model detection; the enable / service-mode flow now drives it end to end, and `read()` treats a macOS USB timeout (errno 60 / "operation timed out" / `USBTimeoutError`) as "nothing yet" rather than a lost device — without that the handshake breaks on a Mac. Still not run against goggles on a Mac by us. If macOS has attached its own driver to the goggles' control interface, `libusb_claim_interface` could fail — not seen, but not ruled out.
- **AVFoundation screen capture needs the Screen Recording permission** (System Settings → Privacy & Security → Screen Recording) the first time; until it is granted, ffmpeg captures a black screen and the launcher moves on looking for a working pipeline. An explicit `--display N` that is not present fails cleanly rather than silently capturing another screen. Not yet confirmed on hardware.
- **On stop the goggles are repainted** (the launcher touches `/data/local/tmp/fb_stop`) so they return to their own view instead of holding the last frame frozen — matters for the OLED panels. A reconnect skips the slow 6-step deploy when the receiver is already running.
- Prerequisites on a Mac: `brew install ffmpeg android-platform-tools libusb` and `pip3 install pyusb`. ffmpeg and adb are also honoured via `$SHRAMKO_FFMPEG` / `$SHRAMKO_ADB`.

No macOS installer is built — the PyInstaller spec is Windows-only. macOS is run from source.

### Corroboration from the upstream macOS port

An independent macOS port exists upstream (`AndriiShramko/shramko-goggles-link` PR #8, by the community). It uses the **same goggle-side code and the same DUML enable flow** as this repo, through a separate `mac/` launcher and a menu-bar app, and its README reports the full flow working on an **Apple Silicon Mac (M1 Pro), macOS 15, DJI Goggles 3 firmware `01.00.1600`**. That is not a test of *our* integrated launcher, but because the goggle-side path is identical it is good evidence the macOS approach works and that the service-mode enable works on a second firmware (`01.00.1600`) as well as the `01.00.1400` verified here. Functional fixes from that port are folded in (the macOS USB-timeout handling, VideoToolbox `-max_ref_frames 1`, repaint-on-stop, skip-redeploy); this repo additionally verifies the receiver's SHA-256 before deploy, which the upstream port does not.

### Does any goggles firmware work?

No — not guaranteed for every firmware. The service-mode (ADB) enable is proven on `01.00.1400` (here) and reported on `01.00.1600` (upstream port). On any other firmware the launcher falls back to searching memory for the SELinux state address; that search found the right address on `01.00.1400`, but on an unknown build it may find nothing (then it stops and says the firmware is not supported yet) and the DUML `cmd_id` scan is likewise unverified there. Everything it does is still temporary and cleared by a reboot, but "works on Goggles 3" should be read as "proven on `01.00.1400`/`01.00.1600`, best-effort elsewhere."

## Not tested, said plainly

- The cable was not pulled by hand and the power button was not pressed by hand in the 1.2.0 runs: the goggles were taken off USB, put into host role and restarted from inside (root shell). What a hand does was seen once, by accident, in the night described above.
- Goggles in charging mode (switched off, on USB power) with 1.2.0: the new message is checked only in the simulation. 1.1.0 met this state live and went on when the goggles were switched on; that code path is the same.
- AMD (`h264_amf`) and Intel (`h264_qsv`) encoders: built in, never run on real AMD or Intel hardware. If one fails to start or the goggles show nothing with it, the program moves on to the next encoder by itself.
- A second physical PC. The other-PC states were produced on one machine by installing and removing the real driver packages.
- Other goggles firmware than 01.00.1400. For unknown firmware the SELinux address is searched for; the search finds the right address on 01.00.1400.
- Windows 11 and Windows 10 older than 2004.

## What changes on the PC and on the goggles

PC: nothing is installed. On a PC where the goggles' control interface has no driver, Windows' in-box WinUSB driver is assigned to that one interface. `ShramkoGogglesLink-Setup-1.2.0.exe --restore-usb` undoes it; installing DJI Assistant 2 later also takes the interface back.

Goggles: service mode (ADB, root) and SELinux permissive last until the goggles are switched off. The receiver files are copied to `/vendor/natartos/` (the `/system` partition is never written); they stay there after a reboot but are only started by this program.

## Not yet

1. Integra / Goggles 2 path (goggles-bridge).
2. Latency measured end to end (not measured; do not quote a number).
3. macOS on real goggles (the code is written in 1.3 — see the macOS section above — but not yet verified on a Mac with goggles); Linux desktop capture.
4. Code signing of the installer (Windows SmartScreen shows "unknown publisher": More info, Run anyway).

## Build

- Goggles side: `bash goggles-mods/build.sh` (unmodified natartos PR #5 sources, pinned in `scripts/fetch_upstreams.ps1`).
- Installer: `powershell -ExecutionPolicy Bypass -File scripts\build_onefile.ps1` (PyInstaller, spec in `packaging/`). The version is written once, as `__version__` in `shramko_goggles_link.py`; the build puts it into the file name and the file properties.
- Icon: `python packaging/icon/make_icon.py` draws `packaging/icon/shramko-goggles-link.ico` (16 to 256 px) and the 1024 px PNG.
- From source: `python shramko_goggles_link.py`.
