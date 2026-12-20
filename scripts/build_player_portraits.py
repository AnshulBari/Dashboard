"""Publish verified, bounded WebP portrait masters and a serverless-safe index.

Downloads are offline and resumable. The frontend build creates the display-size
variants; visitors never download the original photos or invoke a transformer.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
import pprint
import re
import runpy
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from PIL import Image, ImageOps
from dotenv import load_dotenv
from sqlalchemy import text

from backend.utils.player_images import get_player_image_id, _image_id_by_name, _normalize_name


MASTERS = ROOT / "frontend/portrait-sources"
LOCAL = ROOT / "frontend/public/assets/players"
CURATED = ROOT / "data/reference/portrait-originals"
SNAPSHOT = ROOT / "backend/player_portraits_snapshot.py"
REPORT = ROOT / "data/reference/player_portraits.json"
FALLBACK = "/assets/players/default-player.svg"
MAX_WIDTH = 416
THREAD = threading.local()
STOP = threading.Event()


def source_url(key):
    provider, identifier = key.split("-", 1)
    if provider == "espn":
        return ("https://a.espncdn.com/combiner/i?img=/i/headshots/cricket/players/full/"
                f"{identifier}.png&w={MAX_WIDTH}&h={MAX_WIDTH}")
    if provider == "icc":
        # This is the public named transformation used on ICC profile pages.
        return ("https://images.icc-cricket.com/image/upload/t_player-headshot-portrait-lg-webp/"
                f"prd/assets/players/generic/colored/{identifier}.png")
    raise ValueError("Unknown portrait provider")


def download(key, cache):
    data_path = cache / f"{key}.source"
    status_path = cache / f"{key}.status"
    if data_path.exists():
        return data_path.read_bytes(), "cached"
    if status_path.exists() and time.time() - status_path.stat().st_mtime < 14 * 86400:
        return None, status_path.read_text()
    if STOP.is_set():
        return None, "rate-limited"
    if not hasattr(THREAD, "client"):
        THREAD.client = httpx.Client(timeout=15.0, follow_redirects=True)
    try:
        response = THREAD.client.get(source_url(key))
        if response.status_code in (403, 429):
            # Never work around access controls or retry through another host.
            if response.status_code == 429:
                STOP.set()
            status_path.write_text(str(response.status_code))
            return None, str(response.status_code)
        if response.status_code in (404, 410):
            status_path.write_text(str(response.status_code))
            return None, str(response.status_code)
        response.raise_for_status()
        if len(response.content) > 8 * 1024 * 1024:
            return None, "oversized-source"
        image = Image.open(BytesIO(response.content))
        image.load()
        if min(image.size) < 32:
            return None, "placeholder"
        if image.mode == "RGBA" and image.getchannel("A").getextrema()[1] == 0:
            return None, "transparent-placeholder"
        data_path.write_bytes(response.content)
        return response.content, "downloaded"
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return None, type(exc).__name__


def prepare_image(data):
    with Image.open(BytesIO(data)) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGBA")
        if min(image.size) < 32:
            raise ValueError("Source is a placeholder")
        # A square, head-aligned crop matches the UI's existing object-top style.
        width = min(MAX_WIDTH, *image.size)
        image = ImageOps.fit(image, (width, width), Image.Resampling.LANCZOS, centering=(0.5, 0.2))
        output = BytesIO()
        image.save(output, "WEBP", quality=82, method=5)
        pixels = image.resize((24, 24)).tobytes()
        return output.getvalue(), hashlib.sha256(pixels).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=10, choices=range(1, 13))
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    from backend.utils.database import SessionLocal

    cache = Path(tempfile.gettempdir()) / "crease-portrait-downloads"
    cache.mkdir(exist_ok=True)
    MASTERS.mkdir(exist_ok=True)
    with SessionLocal() as db:
        players = [dict(row._mapping) for row in db.execute(text("""
            SELECT p.id, p.canonical_name, p.full_name, p.icc_id,
                   t.canonical_name AS team_name
            FROM players p LEFT JOIN teams t ON t.id = p.team_id
        """))]

    overrides = runpy.run_path(str(ROOT / "scripts/build_player_image_map.py"))["FIXTURE_ESPN_IDS"]
    local_files = {_normalize_name(path.stem.replace("-", " ")): path
                   for directory in (CURATED, LOCAL) if directory.exists()
                   for path in directory.iterdir() if path.suffix.lower() in {".jpg", ".jpeg", ".png"}}
    if "towhid hridoy" in local_files:
        local_files["tawhid hridoy"] = local_files["towhid hridoy"]
    local_by_source = {}
    for player in players:
        pid = str(player["id"])
        espn = get_player_image_id(player["canonical_name"], player["full_name"], pid)
        if not espn:
            espn = (overrides.get((_normalize_name(player["canonical_name"]), _normalize_name(player["team_name"])))
                    or overrides.get((_normalize_name(player["canonical_name"]), "")))
        player["espn_id"] = espn
        local = next((local_files.get(_normalize_name(player.get(field)))
                      for field in ("full_name", "canonical_name")
                      if local_files.get(_normalize_name(player.get(field)))), None)
        keys = [f"espn-{espn}"] if espn else []
        if player.get("icc_id"):
            keys.append(f"icc-{player['icc_id']}")
        player["sources"] = keys
        if local:
            for key in keys:
                local_by_source[key] = local
            if not keys:
                key = "local-" + re.sub(r"[^a-z0-9-]", "", local.stem.casefold())
                player["sources"] = [key]
                local_by_source[key] = local

    primary = {player["sources"][0] for player in players if player["sources"]}
    assets = {}
    fingerprints = defaultdict(set)
    states = Counter()
    source_records = {}

    def fetch_and_prepare(key):
        if key in local_by_source:
            data, status = local_by_source[key].read_bytes(), "existing-local"
        else:
            data, status = download(key, cache)
        if data is None:
            return key, None, status, None
        try:
            optimized, pixels = prepare_image(data)
            stem = f"{key}-{hashlib.sha256(optimized).hexdigest()[:12]}"
            path = MASTERS / f"{stem}.webp"
            path.write_bytes(optimized)
            return key, stem, status, pixels
        except (OSError, ValueError):
            return key, None, "invalid-image", None

    def run(keys):
        if not keys:
            return
        print(f"Checking {len(keys)} portrait sources", flush=True)
        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            pending = [pool.submit(fetch_and_prepare, key) for key in sorted(keys)]
            for future in as_completed(pending):
                key, stem, status, pixels = future.result()
                states[status] += 1
                if stem:
                    assets[key] = stem
                    fingerprints[pixels].add(key)
                    source_records[key] = {"asset": stem, "source": (
                        str(local_by_source[key].relative_to(ROOT)) if key in local_by_source else source_url(key))}
                done += 1
                if done % 250 == 0 or done == len(keys):
                    print(f"Checked {done}/{len(keys)}; verified photos {len(assets)}", flush=True)

    run(primary)
    # Only try the alternate provider where the first source has no photo.
    secondary = {key for player in players if not any(key in assets for key in player["sources"])
                 for key in player["sources"][1:]}
    run(secondary)
    # Some CDNs return the same generic silhouette under many different IDs.
    placeholders = {key for keys in fingerprints.values() if len(keys) >= 5 for key in keys}
    for key in placeholders:
        assets.pop(key, None)
        source_records.pop(key, None)

    commons_path = ROOT / "data/reference/commons_portraits.json"
    commons = json.loads(commons_path.read_text(encoding="utf-8"))["players"] if commons_path.exists() else {}
    publisher_path = ROOT / "data/reference/publisher_portraits.json"
    publisher = json.loads(publisher_path.read_text(encoding="utf-8"))["players"] if publisher_path.exists() else {}
    for player in players:
        if any(key in assets for key in player["sources"]):
            continue
        extra = commons.get(player.get("espn_id")) or publisher.get(player.get("espn_id"))
        if extra and (MASTERS / f"{extra['asset']}.webp").exists():
            prefix = "commons" if extra.get("license") else "publisher"
            key = f"{prefix}-{player['espn_id']}"
            assets[key] = extra["asset"]
            source_records[key] = extra
            player["sources"].append(key)

    urls = {key: f"/assets/players/optimized/v1/{stem}-80.webp" for key, stem in assets.items()}
    by_player = {}
    name_candidates = defaultdict(set)
    unavailable = []
    for player in players:
        pid = str(player["id"])
        url = next((urls[key] for key in player["sources"] if key in urls), FALLBACK)
        by_player[pid] = url
        for field in ("canonical_name", "full_name"):
            if key := _normalize_name(player.get(field)):
                name_candidates[key].add(url)
        if url == FALLBACK:
            unavailable.append({"id": pid, "name": player["canonical_name"]})
    for name, espn in _image_id_by_name().items():
        if url := (urls.get(f"espn-{espn}") or urls.get(f"commons-{espn}") or urls.get(f"publisher-{espn}")):
            name_candidates[name].add(url)
    by_name = {name: next(iter(candidates)) for name, candidates in name_candidates.items() if len(candidates) == 1}
    snapshot = '"""Generated verified portrait URLs. Source CSV/data folders are not deployed."""\n\n'
    snapshot += "PLAYER_PORTRAITS = " + pprint.pformat(by_player, width=125, sort_dicts=True) + "\n\n"
    snapshot += "NAME_PORTRAITS = " + pprint.pformat(by_name, width=125, sort_dicts=True) + "\n"
    SNAPSHOT.write_text(snapshot, encoding="utf-8")
    published_assets = sorted(set(assets.values()))
    (MASTERS / "index.json").write_text(json.dumps({"version": 1, "assets": published_assets}, indent=2) + "\n", encoding="utf-8")
    credits = [record for record in source_records.values() if record.get("license")]
    (MASTERS / "credits.json").write_text(json.dumps(credits, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for path in MASTERS.glob("*.webp"):
        if path.stem not in published_assets:
            path.unlink()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(), "catalog_players": len(players),
        "players_with_photos": len(players) - len(unavailable), "unique_photo_assets": len(set(assets.values())),
        "download_results": dict(states), "sources": source_records, "unavailable": unavailable,
    }
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in {"sources", "unavailable"}}, indent=2), flush=True)
    if STOP.is_set():
        print("Upstream rate limit encountered. The resumable cache is retained; unavailable players keep neutral avatars.", flush=True)


if __name__ == "__main__":
    main()
