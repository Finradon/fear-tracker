# Fear Tracker

A **Fear**, **rest**, **countdown** and **in-game date** tracker for GMs running [Daggerheart](https://www.daggerheart.com/)
over video calls. You change Fear and countdowns from the GNOME top bar (Fear also by keyboard
shortcut), and your players see them as small glowing overlays in your webcam feed, composited
by OBS and sent to Zoom (or any other call app) through the OBS Virtual Camera. When you play in
person, a **table view** shows the same on a phone or tablet that the players can see.

![Overlay themes: ember, frost and blood](docs/themes.png)

When Fear rises, the new pips ignite one by one and the bar shakes. When it falls, they gutter out:

![Overlay animation frames](docs/animation.png)

Countdowns are a separate overlay, so you can place them anywhere in the frame. Each one shows
the remaining value on a die-like badge: consequence countdowns use the theme colour, progress
countdowns are gold. A countdown that reaches 0 bursts and stays lit until you delete it:

![Countdown overlay](docs/countdowns.png)

<img src="docs/menu.png" alt="GNOME top-bar menu" align="right" width="240">

**Features**

- GNOME Shell extension with a `Fear N` top-bar button. Its menu has − and + buttons,
  Short Rest and Long Rest buttons that roll Fear for you and track the short rests left,
  preferences, and Quit.
- Global keyboard shortcuts with an on-screen confirmation. The shortcuts are configurable.
- A configurable maximum (default 12). The value persists across restarts.
- Up to 3 named countdowns at a time, each either a consequence or a progress countdown. You
  add, tick and delete them right in the top-bar menu.
- A rest tracker: 2 short rests per long rest, shown as green dots next to a larger long-rest
  dot. A long rest refills the short rests with an animation.
- An in-game date in the Aventurian calendar (Praios to Namenloser), set with a clock-style
  day and month picker.
- Four transparent overlay pages built for OBS Browser Sources (Fear, countdowns, rests and
  the date), with three themes, five sizes, alignment options and CSS-only animations.
- A full-screen table view for a phone or tablet at the table (in-person play). You switch it
  on in the preferences, and it is the only page shared on your local network.
- A tiny local server (Python standard library only) that is bound to `127.0.0.1`.
- A plain-text fallback (`●●●●●○○○○○○○`) for OBS Text sources.
- A command-line script to set Fear, so you can try everything without GNOME.

<br clear="right">

## How it works

```
GNOME extension ──writes──▶ ~/.config/fear-tracker/fear.json ◀──reads── fear_server.py ──HTTP──▶ overlay.html     (Fear)
                            ~/.config/fear-tracker/fear.txt              (127.0.0.1:8765)        countdowns.html  (countdowns)
                                                                                                    two OBS Browser Sources
                                                                                                         │
                                             Zoom ◀── OBS Virtual Camera (v4l2loopback) ◀── OBS scene ◀──┘
```

The extension writes the state files atomically (temp file plus rename), so readers never see a
partial write. The overlay polls the server a few times per second.

While the table view is on, the server also listens on all network interfaces (port 8766 by
default) and serves only `table.html` and `/state` there, read-only.

## Requirements

- Linux with **GNOME Shell 51** (Wayland). The overlay, server and CLI work without GNOME.
- **Python 3.10+**. No packages need installing.
- **OBS Studio** with the **Browser Source** plugin, and **v4l2loopback** for the virtual camera.
- Any video-call app that accepts a webcam, such as Zoom, Google Meet, Discord or Teams.

## Installation

### 1. OBS and the virtual camera

**Arch / CachyOS**

```sh
sudo pacman -S --needed obs-studio obs-studio-plugin-browser v4l-utils
```

- On Arch, the Browser Source is a separate package (`obs-studio-plugin-browser`). Without it,
  OBS has no "Browser" source.
- **CachyOS kernels** (`linux-cachyos`, `-bore`, `-lts`, …) include the v4l2loopback module.
  Don't install `v4l2loopback-dkms` on them, because it would shadow the built-in module.
  Check with `modinfo v4l2loopback`.
- **Other Arch kernels** need `v4l2loopback-dkms` plus the matching headers package (for
  example `linux-headers`).

**Other distributions:** install OBS and your distribution's v4l2loopback package, which is
usually a DKMS package, and make sure OBS has the browser source (most distro builds and the
Flatpak `com.obsproject.Studio` include it).

**Load the module persistently.** `exclusive_caps=1` is required; without it, Chromium- and
WebRTC-based apps (Zoom included) won't list the camera.

```sh
echo v4l2loopback | sudo tee /etc/modules-load.d/v4l2loopback.conf
echo 'options v4l2loopback devices=1 video_nr=10 card_label="OBS Virtual Camera" exclusive_caps=1' \
  | sudo tee /etc/modprobe.d/v4l2loopback.conf
sudo modprobe -r v4l2loopback 2>/dev/null; sudo modprobe v4l2loopback
v4l2-ctl --list-devices     # should list "OBS Virtual Camera ... /dev/video10"
```

Without this config, OBS loads the module on demand and asks for your password each time you
start the virtual camera.

### 2. The extension and the server

```sh
git clone https://github.com/Finradon/fear-tracker.git ~/.local/src/fear-tracker
cd ~/.local/src/fear-tracker
make install-service        # extension + overlay server as a systemd user service
# or: make install          # extension only; run the server yourself with `make serve`
```

`scripts/install.sh` (which the make targets call) is idempotent. It:
- compiles the settings schema,
- symlinks the extension into `~/.local/share/gnome-shell/extensions/` (`--copy` copies it instead),
- creates the state file,
- optionally installs and starts `systemd/fear-overlay.service`,
- marks the extension enabled.

Keep the clone where it is, because the extension and the service point into it.

**Log out and back in.** GNOME Shell on Wayland only discovers new extensions at login. Then
check:

```sh
gnome-extensions info fear-tracker@local    # State: ACTIVE
```

### 3. OBS scene

1. **Sources → + → Video Capture Device (V4L2)**: choose your real webcam (not "OBS Virtual
   Camera"), then right-click it and choose **Transform → Fit to screen**.
2. **Sources → + → Browser**:
   - URL: `http://127.0.0.1:8765/overlay.html` (add parameters, see below)
   - Width × height: **800 × 100** for the default size (see the table below)
   - Clear the *Custom CSS* field. The page is already transparent.
3. For countdowns, add a second **Browser** source with the URL
   `http://127.0.0.1:8765/countdowns.html` and a size of **520 × 220**. It stays transparent
   while there are no countdowns.
4. For rests, add a third **Browser** source with the URL `http://127.0.0.1:8765/rests.html` and
   a size of **340 × 100**.
5. For the date, add a fourth **Browser** source with the URL `http://127.0.0.1:8765/date.html`
   and a size of **340 × 100**.
6. Keep the browser sources **above** the webcam in the source list, and drag each one where
   you want it. Use `?align=left` or `?align=right` so the content hugs that edge.
7. Click **Start Virtual Camera**.

### 4. Zoom (or another call app)

Start the OBS virtual camera first. Then open **Settings → Video → Camera**, choose **OBS
Virtual Camera**, and untick **Mirror my video**. Zoom only mirrors your own preview, so
participants always see the overlay the right way round. Unticking it makes your preview match
what they see.

Both the native Zoom client (e.g. the AUR `zoom` package) and Flatpak `us.zoom.Zoom` can access
the virtual camera without extra permissions. The web client works too.

## Usage

| Action | Default shortcut |
|---|---|
| Fear +1 | **Ctrl+Super+Page Up** |
| Fear −1 | **Ctrl+Super+Page Down** |
| Reset to 0 | **Ctrl+Super+Home** |

These shortcuts don't clash with GNOME's defaults, and they work on any keyboard layout.

You can also click the top-bar button to use the menu. **Preferences** (in the menu, or
`gnome-extensions prefs fear-tracker@local`) let you set:
- the maximum Fear (1–30),
- the number of players (1–12, default 4), used by the long rest roll,
- the table view (on/off) and its port, see [Table view](#table-view-in-person-play),
- whether the on-screen popup appears,
- the shortcuts: click a row, then press the new combination. Esc cancels and Backspace
  disables the shortcut.

### Rests

**Short Rest** adds 1d4 Fear and **Long Rest** adds 1d4 + the number of players. The extension
rolls the die, and a line below the buttons shows the roll and how much Fear was added. Fear
never goes above the maximum.

The party gets **2 short rests per long rest**. Each Short Rest uses one up; at 0 the Short Rest
button is greyed out until you take a Long Rest, which refills both. The **Short rests left**
row in the menu shows what's left, and its **−** and **+** fix a misclick without rolling Fear.

The rests overlay (`rests.html`) and the table view show one green dot per short rest left
next to a larger green dot for the long rest. A short rest makes a dot flare and go out. A long
rest makes the large dot surge and sends a wave of light along the row that fills the short
rests one by one. While no short rests are left, the long-rest dot pulses.

### Countdowns

The **Countdowns** section of the top-bar menu lists the active countdowns with **−** (tick
down), **+** (tick up) and **✕** (delete). To add one, type a name, set the start value (1–30),
choose **Consequence** or **Progress**, and click **Add** or press Enter. Up to 3 countdowns can
be active at once. A countdown stops at 0 and shows as triggered until you delete it or tick it
back up. The menu stays open while you work, so you can make several changes in a row.

### Date

The **Date** section of the top-bar menu works like the time picker of a clock app: one column
for the day and one for the month, each with a button above (next) and below (previous). Going
past the last day of a month moves on to the 1st of the next month, and going back from the 1st
moves to the last day of the previous month. The months wrap around from Namenloser to Praios.

The year has twelve months of 30 days, Praios, Rondra, Efferd, Travia, Boron, Hesinde, Firun,
Tsa, Phex, Peraine, Ingerimm and Rahja, followed by Namenloser with only 5 days. If you switch to
Namenloser on a later day, the date becomes 5. Namenloser; the picker returns to your day when you
move on to another month.

The date overlay (`date.html`) and the table view show the date in the German format, e.g. "1. Efferd".

### Quit and start again

**Quit Fear Tracker** at the bottom of the menu removes the top-bar button and stops the overlay
server (the `fear-overlay` service). Fear, countdowns, the date and settings are kept. It stays off
after you log in again, until you start it:

```sh
gnome-extensions enable fear-tracker@local && systemctl --user start fear-overlay
```

From the repo, `make start`, `make stop` (the same as Quit) and `make restart` do the same.
`make restart` also picks up a new version of the server. A new version of the extension
itself needs a log out and back in.

### Table view (in-person play)

The table view is a full-screen page with Fear, the date, the rests and the countdowns in large type, for a
phone or tablet that lies on the table. It works in portrait and landscape, in Chrome and Firefox.

1. In **Preferences → Table View**, turn on **Share table view**. The **Address** row and the
   top-bar menu show the address, e.g. `http://192.168.178.25:8766/`. Clicking the menu line
   copies the address.
2. Allow the port in your firewall. With ufw (on by default on CachyOS), allow it from your home
   network only:

   ```sh
   sudo ufw allow from 192.168.0.0/16 to any port 8766 proto tcp
   ```

3. On the phone, connect to the same Wi-Fi and open the address. Tap the page to switch to full
   screen.

The page updates twice a second. If it loses the connection, it dims and shows a red banner
until the server is back. Add `?theme=frost` or `?theme=blood` to the address to change the
colours, or `?motion=0` to turn off the animations.

**Keep the screen on:** browsers only let pages served over HTTPS or from the same computer
keep the screen awake, so the table view can't do it from the phone. Set a long screen timeout
on the phone instead. In Chrome you can also add the address under
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`, and then the page keeps the screen
on by itself.

Anyone on your network can view the table view while it's on, but nobody can change anything
through it. Turn it off when you don't need it.

### Without GNOME

`scripts/set_fear.py` writes the same state files, so the overlay works on any desktop:

```sh
make serve                              # run the server in the foreground
python3 scripts/set_fear.py 5           # set Fear to 5
python3 scripts/set_fear.py +1          # relative change (+N / -N)
python3 scripts/set_fear.py 3 --max 8   # change the maximum
python3 scripts/set_fear.py --add-countdown "Ritual completes" 6 [--progress]
python3 scripts/set_fear.py --tick 1    # tick countdown 1 down (--by N to change the amount)
python3 scripts/set_fear.py --remove-countdown 1
python3 scripts/set_fear.py --short-rest   # use up a short rest (no Fear roll)
python3 scripts/set_fear.py --long-rest    # refill the short rests (no Fear roll)
python3 scripts/set_fear.py --short-rests 1  # set the short rests left (0-2)
python3 scripts/set_fear.py --date 15 Praios  # set the date (month by name or 1-13)
python3 scripts/set_fear.py --table on  # share the table view (--table-port N, default 8766)
python3 scripts/set_fear.py             # print the current state
make demo                               # random walk, to preview the animations
```

To preview the overlay in a normal browser, open `http://127.0.0.1:8765/overlay.html?bg=333`.

## Overlay options

Add these as URL query parameters, e.g.
`http://127.0.0.1:8765/overlay.html?theme=frost&size=sm&align=left`.

| Param | Values | Default |
|---|---|---|
| `theme` | `ember` (purple), `frost` (ice blue), `blood` (crimson) | `ember` |
| `size` | `xs` `sm` `md` `lg` `xl`, or a pip size in px (8–200) | `md` |
| `align` | `left` `center` `right` | `center` |
| `label` | `0` hides the "FEAR 5" label | `1` |
| `count` | `0` hides just the number | `1` |
| `plate` | `0` removes the dark backing plate | `1` |
| `motion` | `0` disables animations (also follows the system's reduced-motion setting) | `1` |
| `poll` | polling interval in ms (100–5000) | `300` |
| `bg` | background colour for browser previews, e.g. `333` (don't use it in OBS) | transparent |

Recommended browser-source sizes for 12 pips with the label shown:

| `size` | Source W × H |
|---|---|
| `xs` | 500 × 60 |
| `sm` | 600 × 80 |
| `md` | 800 × 100 |
| `lg` | 1100 × 130 |
| `xl` | 1400 × 170 |

**Countdown page** (`countdowns.html`) accepts `theme`, `size`, `label` (`0` hides the names),
`plate`, `motion`, `poll` and `bg` as above, plus:

| Param | Values | Default |
|---|---|---|
| `align` | `left` `center` `right` (with `right`, the badge sits on the right) | `left` |
| `valign` | `top` `center` `bottom` | `top` |
| `layout` | `column` (stacked) or `row` (side by side) | `column` |

Recommended sizes for three countdowns: **520 × 220** for `md` in a column, or about
1000 × 80 for `layout=row&size=sm`. Choose `valign` to match the corner you put the source in,
so the list grows away from the edge.

**Rest page** (`rests.html`) accepts `theme` (it only tints the backing plate; the dots are
always green), `size`, `label` (`0` hides "Rests"), `plate`, `motion`, `poll` and `bg` as
above, plus `align` (`left` `center` `right`, default `left`; with `right`, the long-rest dot sits on
the right) and `valign` (`top` `center` `bottom`, default `top`). The recommended size for `md` is
**340 × 100**.

**Date page** (`date.html`) accepts `theme`, `size`, `plate`, `motion`, `poll` and `bg` as
above, plus `align` (`left` `center` `right`, default `left`) and `valign` (`top` `center`
`bottom`, default `top`). The recommended size for `md` is **340 × 100**, which fits the longest
month name.

To shrink an overlay, use a smaller `size` rather than scaling the source down, so it stays
sharp. If the source is too narrow, the pips wrap onto a second row. If the server is
unreachable, the overlay keeps showing the last value.

**Text fallback:** if you can't use the browser source, add a **Text (FreeType 2)** source,
tick *Read from file*, and choose `~/.config/fear-tracker/fear.txt`.

## Configuration

**Server:** `python3 server/fear_server.py [--port N] [--state-dir DIR] [--no-table] [--verbose]`.
`--no-table` keeps the table view off whatever the settings say. You can
also set the environment variables `FEAR_PORT` and `FEAR_STATE_DIR`. To change the port of the
systemd service, run `systemctl --user edit fear-overlay` and add:

```ini
[Service]
Environment=FEAR_PORT=9000
```

The server listens on `127.0.0.1` and serves nothing but the overlay pages and `/state`. Only
while the table view is on, it also listens on all interfaces at the table port, where it serves
just `table.html` and `/state`. It checks the setting every second, so switching the table view
on or off needs no restart.

**State files** live in `$XDG_CONFIG_HOME/fear-tracker/` (normally `~/.config/fear-tracker/`):

- `fear.json`: `{"fear": 5, "max": 12, "updated": <unix ms>, "countdowns": [...]}`. Each
  countdown is `{"id": "a1b2c3d4", "name": "Ritual completes", "start": 6, "value": 4,
  "kind": "consequence"}`, where `kind` is `consequence` or `progress`. There are at most 3.
  `"shortRests": 2` is the number of short rests left (0–2) and `"longRestAt"` the time of the
  last long rest (unix ms, 0 for none); the overlays play the long-rest animation when it
  changes. `"date": {"day": 15, "month": 1}` is the date, with months from 1 (Praios) to 13
  (Namenloser).
- `fear.txt`: `●●●●●○○○○○○○`
- `table.json`: `{"enabled": true, "port": 8766}`, the table-view setting. The extension
  writes it from the preferences.

Any program can write `fear.json`, as long as it does so atomically. The extension picks up
external changes immediately.

## Troubleshooting

**The extension doesn't appear**
- Run `gnome-extensions info fear-tracker@local`. If it shows `State: ERROR`, check the log with
  `journalctl -f -o cat /usr/bin/gnome-shell`.
- Make sure `gsettings get org.gnome.shell disable-user-extensions` returns `false`.
- "Schema could not be found": run `make schemas`, then log out and back in.
- The extension targets GNOME Shell 51 (`gnome-shell --version`).

**A shortcut does nothing**
- Another app may own that combination. Rebind it in Preferences.

**The overlay doesn't update**
- `curl -s http://127.0.0.1:8765/state` should change when you press a shortcut.
- If it doesn't, check `systemctl --user status fear-overlay`.
- If the state changes but OBS doesn't, open the source properties and click **Refresh cache of
  current page**.
- If there is no "Browser" source in OBS, the browser plugin isn't installed.

**The virtual camera is black or missing**
- Check `lsmod | grep v4l2loopback` and `v4l2-ctl --list-devices`.
- Start the OBS virtual camera *before* selecting it in Zoom. With `exclusive_caps=1`, the
  device only appears once OBS is writing to it.
- Make sure `/sys/module/v4l2loopback/parameters/exclusive_caps` starts with `Y`.

**The phone can't open the table view**
- The phone must be on the same network, not on mobile data or a guest Wi-Fi.
- `journalctl --user -u fear-overlay` should show `Table view: http://…`. "cannot bind" means
  another program uses the port; choose another one in the preferences.
- The firewall must allow the port (see step 2 in [Table view](#table-view-in-person-play)).
  Test from this computer with `curl -I http://<address>:8766/table.html`; a 200 there and a
  timeout on the phone usually means the firewall.

**The video is mirrored:** in Zoom, go to Settings → Video and untick *Mirror my video*.

## Development

```sh
make test     # unit tests for the state format, server and CLI (standard library unittest)
make check    # tests + strict schema compile (+ JS syntax check if node is available)
make pack     # build a zip for `gnome-extensions install`
```

To test the extension without logging out, run it in a nested GNOME Shell. Since GNOME 49 this
needs the `mutter-devkit` package:

```sh
dbus-run-session gnome-shell --devkit --wayland
```

```
extension/fear-tracker@local/   GNOME Shell extension (ESM), prefs, GSettings schema
server/                         fear_server.py (HTTP) and fearstate.py (file format)
overlay/overlay.html            the OBS browser-source page (single file, no build step)
overlay/countdowns.html         the countdown browser-source page
overlay/rests.html              the rest browser-source page
overlay/date.html               the date browser-source page
overlay/table.html              the table view for a phone or tablet
scripts/                        install.sh, uninstall.sh, set_fear.py
systemd/fear-overlay.service    optional user service for the server
tests/                          unit tests
```

## Uninstall

```sh
make uninstall                  # keeps ~/.config/fear-tracker
scripts/uninstall.sh --purge    # also removes the state files
```

If you no longer need the module config, also remove `/etc/modules-load.d/v4l2loopback.conf`
and `/etc/modprobe.d/v4l2loopback.conf`.

## License

MIT, see [LICENSE](LICENSE).

This is an unofficial fan project and is not affiliated with Darrington Press. Daggerheart is a
trademark of Darrington Press.
