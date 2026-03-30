# rpi_jukebox
![rPi Jukebox](./images/jukebox.png)
Jukebox for playing music on a Sonos speaker using NFC cards and a Raspberry Pi. Includes a web-based admin UI for managing card-to-song mappings from any device on the network.

## Quickstart
1. Copy `rpi_jukebox.config-EXAMPLE` to `rpi_jukebox.config`
2. Update with your Sonos player IP address and preferred volume
3. Run the web server: `python3 jukebox_server.py`
4. Open the admin UI at `http://<pi-hostname>:8080` from any device on the network
5. Scan an NFC card — it will appear as a pending card in the UI
6. Click the card alert to assign a song from your Sonos Favorites, search your library, or paste a URI directly

## Parts List
### Raspberry pi
![rpi 1b+](./images/raspberry_pi_1bp.png)
Old Raspberry Pi 1 B+ I had, loaded with Raspbian Bullseye 32bit lite

### Case
![c4labs pi squared case](./images/pisquaredcase.png)
I wanted a case that was reasonably priced, looked nice, and tall enough for the NFC Hat
  https://www.c4labs.com/product/pi-squared-case-raspberry-pi-3-b-color-and-height-options/

### NFC Reader
![waveshare nfc hat](./images/pn532-nfc-hat.png)
Got the PN532 NFC hat from Waveshare https://www.waveshare.com/pn532-nfc-hat.htm

### Wifi dongle
Since the Pi 1B+ does not have Wifi, I used a TPLink Archer T2U Nano Wifi dongle based on the RTL8812AU chipset and compiled the driver from https://github.com/aircrack-ng/rtl8812au.git

### NFC Cards
For NFC cards, I picked up a stack of blank NTAG215 cards from Amazon  

https://www.amazon.com/Rewritable-Business-Compatible-NFC-Enabled-Devices%EF%BC%8810pcs%EF%BC%89/dp/B0BKSYWG3N/ref=sr_1_6?keywords=NTAG215&qid=1690313515&sr=8-6&th=1

### Card Labels
Used some inkjet printable 2"x4" shipping labels so that I could print what song is on the card

## Running the Application

### Web server mode (recommended)

Runs the NFC jukebox and the admin UI together in a single process:

```bash
# Default config path, port 8080
python3 jukebox_server.py

# Custom config or port
python3 jukebox_server.py -c /path/to/config --port 8080

# Development mode — no Pi/NFC hardware required
python3 jukebox_server.py --no-nfc -c rpi_jukebox.config-EXAMPLE
```

The admin UI is available at `http://<pi-hostname>:8080`.

### Legacy headless mode

Original mode with no web UI. Use this if you don't need the admin interface:

```bash
python3 rpi_jukebox.py [-c config_file]
```

## Web Admin UI

The admin UI (`static/index.html`) is a single-page app served by the web server. It provides:

- **Mappings table** — view, edit, and delete all card-to-song assignments
- **Pending card alerts** — when an unregistered card is scanned, a real-time alert appears; click it to assign a song immediately
- **Assign modal** with three tabs:
  - **Favorites** — browse and select from your Sonos Favorites; supports shuffle and per-card volume override
  - **Search Tracks** — search your Sonos music library by name
  - **Paste URI** — enter a Sonos URI directly
- **Use Currently Playing** — one-click button to assign whatever is currently playing on the Sonos to the card
- Live updates via Server-Sent Events (SSE) — all open browser tabs stay in sync automatically

## REST API

The web server exposes a REST API used by the admin UI:

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/mappings` | List all card mappings |
| `PUT` | `/api/mappings/{uid}` | Create or update a mapping |
| `DELETE` | `/api/mappings/{uid}` | Remove a mapping |
| `GET` | `/api/pending` | List unregistered cards that have been scanned |
| `DELETE` | `/api/pending/{uid}` | Dismiss a pending card |
| `GET` | `/api/favorites` | List Sonos Favorites |
| `GET` | `/api/now-playing` | Get currently playing track info |
| `GET` | `/api/search?q=` | Search the Sonos music library |
| `GET` | `/api/events` | SSE stream for real-time card-scan events |

## Setup Utilities

Run these from the project root to help populate `music_map.csv` manually:

```bash
# Get URI of currently playing track on Sonos (play a song first, then run)
python3 util/sonos_get_trackuri.py [-c config_file]

# List all Sonos Favorites with their URIs
python3 util/sonos_get_favuri.py [-c config_file]
```

## Config file options

Copy `rpi_jukebox.config-EXAMPLE` to the path specified in `util/defaults.py` (`CONFIG_PATH`). Default is `/home/pi/rpi_jukebox/rpi_jukebox.config`.

```
[rpi_jukebox]
jukebox_file = /home/pi/rpi_jukebox/music_map.csv
debounce_time = 10
sonos_ip = 10.10.10.10
sonos_vol = 45
log_host = 10.10.10.100
log_port = 51404
```

| Config Option | Notes |
|---|---|
| `jukebox_file` | Path to the CSV file that maps NFC cards to Sonos URIs |
| `debounce_time` | Seconds to sleep after a card scan to prevent re-reads |
| `sonos_ip` | IP address of the Sonos speaker to control |
| `sonos_vol` | Volume to ramp to on each play request (0–100) |
| `log_host` | Optional remote syslog host |
| `log_port` | Optional UDP port for the remote syslog host |

## music_map CSV file format and options

The CSV file has three columns:

```
rfid_uid,media_desc,sonos_uri
```

Example rows:

```
04176b07196c80,Wham!: Last Christmas,x-sonosapi-hls-static:ALkSOiF_vVVPP7JuAy3cDs-26ZPvT_Exmu0q55JkBCkBw47N?sid=284&flags=8&sn=3
04176b07196c81,Holiday Favourites (shuffle),x-SONOSFAV:SHUF:Holiday Favourites
04176b07196c82,Chill Mix (low volume),x-SONOSFAV:VOL35:Chill Mix
```

### URI formats

- **Direct track URI** — `x-sonosapi-hls-static:...` obtained via `sonos_get_trackuri.py` or the admin UI search/now-playing feature
- **Sonos Favorite** — `x-SONOSFAV:[options]:[favorite_name]` where options are comma-separated:
  - `SHUF` — shuffle the queue
  - `VOL<0-100>` — override volume for this card (e.g. `VOL35`)
  - Example: `x-SONOSFAV:SHUF,VOL40:My Playlist`

The CSV is updated immediately when mappings are added, changed, or deleted via the admin UI.

## util helpers

### sonos_get_favuri.py
Uses SoCo to list all saved Sonos Favorites with their URIs. Useful for constructing `x-SONOSFAV` entries manually.

### sonos_get_trackuri.py
Uses SoCo to print the name and URI of the currently playing track.

## pn532 reader
Using the pn532 python library that Waveshare makes available and followed the instructions to configure the PN532 jumpers and switches for I2C mode.

https://www.waveshare.com/wiki/PN532_NFC_HAT

GPIO pins used: 20 (reset), 16 (request).

## Watchdog / Auto-restart

`jukebox_watchdog.sh` checks if the jukebox process is running and restarts it via `nohup`. Update the script to watch `jukebox_server.py` if using web server mode. Add it to crontab for automatic recovery after a crash or reboot.

## sonos quirks
Radio stations, YouTube Music playlists, and Spotify playlists don't work reliably with `SoCo.add_uri_to_queue(uri)`. The workaround is to save these as Sonos Favorites and use the `x-SONOSFAV` URI format, which looks up the favorite by name via `get_sonos_favorites()` and passes the reference object to `add_to_queue()`.

## Dependencies

Install via `pip install -r requirements.txt`.

- `soco` — Sonos control
- `serial` — UART support in the PN532 driver
- `tendo` — singleton enforcement (legacy headless mode)
- `fastapi` + `uvicorn` — web server

### lxml on older Raspberry Pi hardware

`soco` will attempt to pull in `lxml` as an optional XML accelerator, which requires compilation and can fail on older Pi hardware (e.g. Pi 1 B+). `lxml` is not required — `soco` falls back to Python's built-in `xml.etree.ElementTree` with no functional difference for this project.

To prevent pip from trying to install `lxml`:

```bash
pip install -r requirements.txt --constraint <(echo "lxml==0.0.0")
```

Or create a `constraints.txt` containing `lxml==0.0.0` and run:

```bash
pip install -r requirements.txt -c constraints.txt
```

## Logging
NFC card scan requests are logged via syslog. Any unregistered card scan appears in the log with its UID — you can use this to identify new cards before assigning them, or track which songs are played most often.

Use `log_host` and `log_port` in the config file to forward syslog to a remote host. In web server mode, unregistered cards also appear as real-time alerts in the admin UI.
