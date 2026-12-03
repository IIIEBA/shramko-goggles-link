# Shramko Goggles Link — SteamOS / Linux

Mirror the screen of a Steam Machine, Steam Deck or another Linux PC into **DJI Goggles 3** (with head tracking) or, experimentally,
**Goggles 2 / Integra** over USB. The goggle-side code and the USB / deploy code are the same as on Windows and
macOS; only the PC side is new: screen grab with ffmpeg's **kmsgrab** (or **x11grab**) and H.264
encoding on the graphics card through **VAAPI** (or x264 on the processor).

> **Status: not yet run on SteamOS hardware or with goggles from Linux.** Checked so far, in a Linux
> container: the unit tests, the sender self-test with x11grab + x264, and that this ffmpeg accepts
> every option used for kmsgrab and VAAPI. The first run on a real Steam Machine is the test; see
> "First run" below for what to check and in which order.

> **Temporary root / warranty.** The goggles are put into a temporary service (ADB) mode, undone by
> powering them off and on; nothing is written to their system partition. It may still affect your
> DJI warranty or account. See [docs/warnings.md](../docs/warnings.md).

## Install

In **Desktop Mode**, in Konsole:

```
git clone <this repository>
cd shramko-goggles-link
bash steamos/setup.sh
```

The script installs nothing into the read-only system image. It creates `.venv` (pyusb, and PySide6 for the app window), downloads
`adb` when the system has none, adds the app entry, and asks before two steps that need `sudo`
(on SteamOS set a password first with `passwd`):

1. a udev rule so the logged-in user may open the goggles on USB;
2. a copy of ffmpeg with the capability `CAP_SYS_ADMIN`, which kmsgrab needs to read the picture on
   the display. This is the only grab that works in Game Mode. Any program of this user can run that
   copy and so read the screen; skip it with `--no-sudo` if you do not want that (then only an X11
   desktop can be grabbed).

After a SteamOS update that changes ffmpeg or Python, run `bash steamos/setup.sh` again.

## Use it

1. Plug the goggles into the PC, **then power them on**.
2. **Desktop Mode:** open "Shramko Goggles Link" from the application menu.
   **Game Mode:** in Desktop Mode right-click that entry > "Add to Steam" once; then start it from
   Library > Non-Steam, press the Steam button and switch to your simulator. The stream keeps running.
3. Pick **This screen** or **Test pattern**, a zoom, then **Start**. With a controller: D-pad moves,
   A chooses, B stops. Stop returns Goggles 3 to their normal view. On Goggles 2 / Integra open
   **More > DJI Virtual Flight** in the goggles; leave it to get the normal view back.
   (Without PySide6 the app shows plain dialogs with the same choices.)
4. If the streamer ends by itself, a dialog shows its last lines. Full output: `/tmp/goggles-stream.log`;
   the app's own log: `/tmp/goggles-app.log`.

Command line:

```
.venv/bin/python steamos/goggles_link_steamos.py --detect         # read-only check, changes nothing
.venv/bin/python steamos/goggles_link_steamos.py                  # stream the screen
.venv/bin/python steamos/goggles_link_steamos.py --source test    # test pattern
.venv/bin/python steamos/check_capture.py                         # which grab + encoder work, no goggles
```

Head tracking goes to UDP 4242 (opentrack), as on the other systems.

## First run: what to check, in order

1. `bash steamos/setup.sh` ends with a table of grab + encoder pairs. `kmsgrab + h264_vaapi: ok` is
   the goal. Run `.venv/bin/python steamos/check_capture.py` again over ssh while the PC is in Game
   Mode: kmsgrab reads the display, so the result is the one for Game Mode.
2. `.venv/bin/python steamos/goggles_link_steamos.py --detect` with the goggles on: it must name
   the model.
3. `--source test`: a test pattern in the goggles proves USB, adb, deploy and the encoder.
4. Then the screen.

Known unknowns:

- **Goggles 2 / Integra from Linux.** Their video path was run from macOS only. On Linux a kernel
  driver may hold the goggles' USB interfaces; the log then says so.

- **VAAPI and the goggles' decoder.** VAAPI writes an 8-bit `frame_num`; the goggles are known good
  with 4 bits. If the goggles get frames but show none, the sender switches to x264 by itself
  (50 frames per second). Force one with `--encoder libx264` or `--encoder h264_vaapi`.
- **kmsgrab takes one plane.** The mouse pointer is not in the picture, and when gamescope puts
  the game and an overlay on separate planes only one of them is grabbed.
- **Two graphics cards.** The card with a connected display is used; override with
  `SHRAMKO_DRM_CARD=/dev/dri/card1` (and `SHRAMKO_DRM_RENDER=/dev/dri/renderD129`).
- **Wayland desktop without the ffmpeg copy.** x11grab then shows only X11 windows or black.
- **`/home` mounted `nosuid`.** File capabilities are ignored there and kmsgrab reports
  "Operation not permitted"; put the copy elsewhere and set `SHRAMKO_FFMPEG` to it.

## Remove

```
sudo rm /etc/udev/rules.d/70-shramko-goggles.rules
rm -rf ~/.local/share/shramko-goggles-link ~/.local/share/applications/shramko-goggles-link.desktop
rm -rf .venv platform-tools
```

License: **AGPL-3.0-or-later**, same as the rest of the project.
