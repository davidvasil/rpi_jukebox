#!/usr/bin/env python3
"""
Jukebox web server — NFC jukebox playback + web admin UI combined.

Run:
    python3 jukebox_server.py [-c config_file] [--port 8080]
    python3 jukebox_server.py --no-nfc          # dev/test mode, no Pi hardware

Admin UI accessible at: http://<pi-hostname>:8080
"""
import argparse
import asyncio
import csv
import json
import logging
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from soco import SoCo

sys.path.insert(0, str(Path(__file__).parent))
from util.defaults import CONFIG_PATH
from util.helpers import GracefulKiller, load_jukebox_config, load_rfid_csv, setup_logging

# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------
logger = logging.getLogger("rpi_jukebox")
config: dict = {}
mappings: dict = {}       # uid_hex -> {"media_desc": str, "sonos_uri": str}
pending_cards: dict = {}  # uid_hex -> timestamp (float)
state_lock = threading.Lock()
csv_path: Optional[Path] = None

# Pub-sub for Server-Sent Events (supports multiple browser tabs)
_sse_queues: list = []
_sse_lock = threading.Lock()


def publish_event(event: dict) -> None:
    with _sse_lock:
        for q in _sse_queues:
            q.put(event)


# ---------------------------------------------------------------------------
# CSV persistence
# ---------------------------------------------------------------------------

def save_mappings() -> None:
    with state_lock:
        rows = list(mappings.items())
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["rfid_uid", "media_desc", "sonos_uri"])
        writer.writeheader()
        for uid, entry in rows:
            writer.writerow({
                "rfid_uid": uid,
                "media_desc": entry["media_desc"],
                "sonos_uri": entry["sonos_uri"],
            })


# ---------------------------------------------------------------------------
# Playback  (ported from rpi_jukebox.process_jukebox_request)
# ---------------------------------------------------------------------------

def play_uri(sonos_uri: str) -> None:
    """Connect to Sonos and play the given URI."""
    sonos_vol = config["sonos_vol"]
    sc = SoCo(config["sonos_ip"])
    sc.play_mode = "NORMAL"

    if sonos_uri.startswith("x-SONOSFAV:"):
        # Format: x-SONOSFAV:OPTS:FAVORITE_NAME
        # OPTS examples: "", "SHUF", "VOL20", "SHUF,VOL20"
        fav_name = ":".join(sonos_uri.split(":")[2:])
        fav_opts = sonos_uri.split(":")[1].split(",")

        fav_list = sc.music_library.get_sonos_favorites()
        fav_ref = None
        for fav in fav_list:
            if fav.reference.title == fav_name:
                fav_ref = fav.reference
                break
        if fav_ref is None:
            logger.info(f"No favorite found matching '{fav_name}'")
            return

        sc.unjoin()
        sc.clear_queue()
        sc.add_to_queue(fav_ref)
        if "SHUF" in fav_opts:
            sc.shuffle = True
        fav_vol = next((x for x in fav_opts if x.startswith("VOL")), None)
        if fav_vol:
            try:
                sonos_vol = int(fav_vol[3:])
            except ValueError:
                pass
    else:
        sc.unjoin()
        sc.clear_queue()
        sc.add_uri_to_queue(uri=sonos_uri)

    sc.ramp_to_volume(sonos_vol, ramp_type="AUTOPLAY_RAMP_TYPE")
    sc.play_from_queue(index=0)


# ---------------------------------------------------------------------------
# NFC polling thread
# ---------------------------------------------------------------------------

def nfc_thread(pn532, killer: GracefulKiller) -> None:
    debounce_time = config.get("debounce_time", 10)
    logger.info("NFC thread started — waiting for cards...")
    while not killer.kill_now:
        try:
            uid_bytes = pn532.read_passive_target(timeout=0.5)
        except RuntimeError as e:
            logger.error(f"NFC read error: {e}")
            continue

        if uid_bytes is None:
            continue

        uid_hex = uid_bytes.hex()

        with state_lock:
            is_known = uid_hex in mappings
            entry = mappings.get(uid_hex)

        if is_known:
            logger.info(f"Playing: {entry['media_desc']} (card {uid_hex})")
            try:
                play_uri(entry["sonos_uri"])
            except Exception as e:
                logger.error(f"Playback error: {e}")
            # Hold off reading again so the card doesn't re-trigger while held
            time.sleep(debounce_time)
        else:
            logger.info(f"Unregistered card: {uid_hex}")
            with state_lock:
                is_new = uid_hex not in pending_cards
                pending_cards[uid_hex] = time.time()
            if is_new:
                publish_event({"type": "pending_card", "uid": uid_hex})
            time.sleep(1)  # avoid log spam if card stays on reader

    logger.info("NFC thread exiting")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="Jukebox Admin")
STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    return HTMLResponse(
        content=(STATIC_DIR / "index.html").read_text(),
        headers={"Cache-Control": "no-store"},
    )


# --- Mappings ---

class MappingBody(BaseModel):
    media_desc: str
    sonos_uri: str


@app.get("/api/mappings")
async def api_get_mappings():
    with state_lock:
        return [{"uid": uid, **entry} for uid, entry in mappings.items()]


@app.put("/api/mappings/{uid}")
async def api_upsert_mapping(uid: str, body: MappingBody):
    with state_lock:
        mappings[uid] = {"media_desc": body.media_desc, "sonos_uri": body.sonos_uri}
        pending_cards.pop(uid, None)
    save_mappings()
    publish_event({"type": "mappings_changed"})
    return {"ok": True}


@app.delete("/api/mappings/{uid}")
async def api_delete_mapping(uid: str):
    with state_lock:
        if uid not in mappings:
            raise HTTPException(status_code=404, detail="Not found")
        del mappings[uid]
    save_mappings()
    publish_event({"type": "mappings_changed"})
    return {"ok": True}


# --- Pending (unregistered) cards ---

@app.get("/api/pending")
async def api_get_pending():
    with state_lock:
        return [{"uid": uid, "timestamp": ts} for uid, ts in pending_cards.items()]


@app.delete("/api/pending/{uid}")
async def api_dismiss_pending(uid: str):
    with state_lock:
        pending_cards.pop(uid, None)
    return {"ok": True}


# --- Sonos ---

@app.get("/api/favorites")
async def api_get_favorites():
    try:
        sc = SoCo(config["sonos_ip"])
        favs = sc.music_library.get_sonos_favorites()
        result = []
        for fav in favs:
            try:
                # Use fav.reference.title — this is what rpi_jukebox matches against
                title = fav.reference.title
            except AttributeError:
                title = fav.title
            result.append({"title": title})
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/now-playing")
async def api_now_playing():
    try:
        sc = SoCo(config["sonos_ip"])
        track = sc.get_current_track_info()
        uri = track.get("uri", "")
        if not uri:
            raise HTTPException(status_code=404, detail="Nothing is currently playing")
        return {
            "title": track.get("title", ""),
            "artist": track.get("artist", ""),
            "uri": uri,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/search")
async def api_search_tracks(q: str = ""):
    if not q.strip():
        return []
    try:
        sc = SoCo(config["sonos_ip"])
        results = sc.music_library.get_music_library_information(
            "tracks", search_term=q.strip(), max_items=50
        )
        tracks = []
        for t in results:
            try:
                uri = t.resources[0].uri
            except (IndexError, AttributeError):
                continue
            tracks.append({
                "title": t.title,
                "artist": getattr(t, "creator", ""),
                "album": getattr(t, "album", ""),
                "uri": uri,
            })
        return tracks
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- Server-Sent Events ---

@app.get("/api/events")
async def api_events():
    q: queue.Queue = queue.Queue()
    with _sse_lock:
        _sse_queues.append(q)

    async def stream():
        try:
            while True:
                try:
                    event = q.get_nowait()
                    yield f"data: {json.dumps(event)}\n\n"
                except queue.Empty:
                    yield 'data: {"type":"ping"}\n\n'
                    await asyncio.sleep(2)
        except asyncio.CancelledError:
            pass
        finally:
            with _sse_lock:
                try:
                    _sse_queues.remove(q)
                except ValueError:
                    pass

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Jukebox server with web admin UI")
    ap.add_argument("-c", "--config_file", default=CONFIG_PATH)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument(
        "--no-nfc",
        action="store_true",
        help="Skip NFC hardware init (for development/testing without a Pi)",
    )
    args = ap.parse_args()

    config.update(load_jukebox_config(args.config_file))
    csv_path = Path(config["jukebox_file"])
    mappings.update(load_rfid_csv(config["jukebox_file"]))
    logger = setup_logging(config["log_host"], config["log_port"])
    logger.info("Starting jukebox server")

    killer = GracefulKiller()

    if not args.no_nfc:
        try:
            import RPi.GPIO as GPIO
            from pn532 import PN532_I2C

            pn532_dev = PN532_I2C(debug=False, reset=20, req=16)
            ic, ver, rev, support = pn532_dev.get_firmware_version()
            logger.info(f"Found PN532 firmware version: {ver}.{rev}")
            pn532_dev.SAM_configuration()

            t = threading.Thread(
                target=nfc_thread, args=(pn532_dev, killer), daemon=True
            )
            t.start()
        except Exception as e:
            logger.error(f"Failed to initialize NFC reader: {e}")
            sys.exit(1)

    try:
        uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="warning")
    finally:
        killer.kill_now = True
        if not args.no_nfc:
            try:
                import RPi.GPIO as GPIO
                GPIO.cleanup()
            except Exception:
                pass
        logger.info("Jukebox server stopped")
