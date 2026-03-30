# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A Raspberry Pi-based jukebox that plays music on a Sonos speaker when NFC cards are scanned. NFC card UIDs are mapped to Sonos URIs via a CSV file. Uses a Waveshare PN532 NFC Hat connected via I2C.

## Running the Application

**Recommended: Web server mode** — runs the jukebox + admin UI together:
```bash
# Default config path (/home/pi/rpi_jukebox/rpi_jukebox.config), port 8080
python3 jukebox_server.py

# Custom config or port
python3 jukebox_server.py -c /path/to/config --port 8080

# Development mode (no Pi/NFC hardware required)
python3 jukebox_server.py --no-nfc -c rpi_jukebox.config-EXAMPLE
```

The admin UI is available at `http://<pi-hostname>:8080` from any device on the network.

**Legacy: headless mode** (no web UI):
```bash
python3 rpi_jukebox.py [-c config_file]
```

## Setup Utilities

Run these from the project root directory to populate `music_map.csv`:

```bash
# Get URI of currently playing track on Sonos (play a song first, then run)
python3 util/sonos_get_trackuri.py [-c config_file]

# List all Sonos Favorites with their URIs
python3 util/sonos_get_favuri.py [-c config_file]
```

## Configuration

Copy `rpi_jukebox.config-EXAMPLE` to the path specified in `util/defaults.py` (`CONFIG_PATH`). Key settings:
- `jukebox_file`: Path to the CSV music map
- `sonos_ip`: IP address of the target Sonos speaker
- `sonos_vol`: Default playback volume (0–100)
- `debounce_time`: Seconds to sleep after a play request (prevents re-reads)
- `log_host`/`log_port`: Optional remote syslog for tracking plays

## Music Map CSV Format

Three columns: `rfid_uid`, `media_desc`, `sonos_uri`

Two URI formats:
- **Direct track**: `x-sonosapi-hls-static:...` (obtained via `sonos_get_trackuri.py`)
- **Sonos Favorite**: `x-SONOSFAV:[options]:[favorite_name]` where options are comma-separated `SHUF` (shuffle) and/or `VOL<0-100>` (volume override)

## Architecture

### Web server (`jukebox_server.py`) — primary entry point
Runs two things in one process:
1. **NFC polling thread**: polls PN532 → if registered card, calls `play_uri()` then sleeps `debounce_time`; if unregistered card, adds to `pending_cards` dict and broadcasts an SSE event.
2. **FastAPI web server** (uvicorn): serves the admin UI at `/` and a REST API.

Shared state (`mappings`, `pending_cards`) is protected by `state_lock`. Changes are written back to the CSV immediately. A pub-sub `_sse_queues` list broadcasts events to all connected browser tabs.

### Legacy headless mode (`rpi_jukebox.py`)
Same NFC loop without the web server. Uses `tendo.singleton` to prevent multiple instances. `process_jukebox_request()` is a function that takes `config` + `sonos_uri`.

### Playback
Both modes call Sonos via `SoCo(config["sonos_ip"])`. Two URI types:
1. **Direct URI** (`x-sonosapi-hls-static:…`): unjoin → clear queue → `add_uri_to_queue` → ramp volume → play.
2. **Favorite** (`x-SONOSFAV:OPTS:NAME`): look up `fav.reference.title == NAME` in `get_sonos_favorites()` → `add_to_queue` → optional shuffle/volume → play.

### Web admin (`static/index.html`)
Single-page vanilla JS app. Uses SSE (`/api/events`) for real-time card-scan notifications. Three tabs in the assign modal: Favorites (from `/api/favorites`), Search Tracks (from `/api/search?q=`), and Paste URI.

**`pn532/`**: Waveshare/Adafruit PN532 driver. Uses `PN532_I2C` with GPIO pins 20 (reset) and 16 (request). `read_passive_target()` returns the card UID as a bytearray, hex-formatted as the dict key.

**`util/helpers.py`**: `load_jukebox_config`, `load_rfid_csv`, `setup_logging`, `GracefulKiller`.

## Watchdog / Auto-restart

`jukebox_watchdog.sh` checks if `jukebox_server.py` is running and restarts it via `nohup`. Add to crontab to enable automatic recovery.

## Dependencies

Install via: `pip install -r requirements.txt`
- `soco`: Sonos control
- `serial`: UART support in PN532 driver
- `tendo`: Singleton enforcement (legacy mode)
- `fastapi` + `uvicorn`: Web server
