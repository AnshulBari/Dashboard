"""Supplement missing headshots through exact, published Cricbuzz identity links."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys
import tempfile
import threading
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from dotenv import load_dotenv
from sqlalchemy import text

from backend.player_portraits_snapshot import PLAYER_PORTRAITS
from backend.utils.player_images import get_player_image_id


def main():
    load_dotenv(ROOT / ".env")
    from backend.utils.database import SessionLocal
    prepare = runpy.run_path(str(ROOT / "scripts/build_player_portraits.py"))["prepare_image"]
    cache = Path(tempfile.gettempdir()) / "crease-publisher-portraits"
    cache.mkdir(exist_ok=True)
    candidates = defaultdict(dict)
    refs = ROOT / "data/reference/publisher_identities.json"
    if not refs.exists():
        cached_refs = Path(tempfile.gettempdir()) / "crease-cricbuzz-identities.json"
        if cached_refs.exists():
            refs.write_text(cached_refs.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            query = ('SELECT DISTINCT ?espn ?url WHERE { ?player wdt:P2697 ?espn. '
                     '?player ?property ?statement. ?statement prov:wasDerivedFrom/pr:P854 ?url. '
                     'FILTER(CONTAINS(STR(?url), "cricbuzz.com/profiles/")) }')
            response = httpx.get("https://query.wikidata.org/sparql", params={"query": query, "format": "json"},
                                 timeout=60.0, headers={"User-Agent": "Crease/1.0 (https://crease-iota.vercel.app)"})
            response.raise_for_status()
            refs.write_text(json.dumps(response.json()["results"]["bindings"]), encoding="utf-8")
    for row in json.loads(refs.read_text(encoding="utf-8")):
        url = row["url"]["value"]
        parsed = urlparse(url)
        match = re.match(r"/profiles/(\d+)(?:/[^?#]*)?", parsed.path)
        if parsed.hostname in {"www.cricbuzz.com", "cricbuzz.com"} and match:
            candidates[row["espn"]["value"]][match[1]] = "https://www.cricbuzz.com" + parsed.path
    with (ROOT / "data/reference/cricsheet-register/people.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("key_cricinfo") and row.get("key_cricbuzz"):
                identifier = row["key_cricbuzz"]
                candidates[row["key_cricinfo"]][identifier] = f"https://www.cricbuzz.com/profiles/{identifier}/player"
    names = defaultdict(set)
    with SessionLocal() as db:
        for row in db.execute(text("SELECT id,canonical_name,full_name FROM players")).mappings():
            if PLAYER_PORTRAITS.get(str(row["id"]), "").endswith(".webp"):
                continue
            espn = get_player_image_id(row["canonical_name"], row["full_name"], str(row["id"]))
            if espn and len(candidates.get(espn, {})) == 1:
                names[espn].add(row["canonical_name"])
    tasks = [(espn, next(iter(candidates[espn].values()))) for espn in names]
    stopped = threading.Event()

    def fetch(task):
        espn, url = task
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                profile_path = cache / f"{espn}.html"
                if profile_path.exists():
                    page = profile_path.read_text(encoding="utf-8")
                elif stopped.is_set():
                    return None
                else:
                    response = client.get(url)
                    if response.status_code == 429:
                        stopped.set()
                    response.raise_for_status()
                    page = response.text
                    profile_path.write_text(page, encoding="utf-8")
                # Read the public profile's own headshot field, not news photos
                # or images selected by matching a person's name.
                for _ in range(3):
                    page = page.replace('\\"', '"')
                profile_id = re.search(r"/profiles/(\d+)", url)[1]
                match = next((candidate for candidate in re.finditer(r'"faceImageId"\s*:\s*(\d+)', page)
                              if f"/profiles/{profile_id}/" in page[max(0, candidate.start() - 1200):candidate.start()]), None)
                if not match or match[1] == "0":
                    return None
                face = match[1]
                photo_url = f"https://static.cricbuzz.com/a/img/v1/416x416/i1/c{face}/player.jpg"
                photo_path = cache / f"{espn}-{face}.source"
                if photo_path.exists():
                    data = photo_path.read_bytes()
                elif stopped.is_set():
                    return None
                else:
                    response = client.get(photo_url)
                    if response.status_code == 429:
                        stopped.set()
                    response.raise_for_status()
                    data = response.content
                    photo_path.write_bytes(data)
            optimized, pixels = prepare(data)
            stem = f"publisher-{espn}-{hashlib.sha256(optimized).hexdigest()[:12]}"
            (ROOT / "frontend/portrait-sources" / f"{stem}.webp").write_bytes(optimized)
            return espn, {"asset": stem, "names": sorted(names[espn]), "source": url,
                          "image_source": photo_url, "face_id": face, "fingerprint": pixels}
        except (httpx.HTTPError, OSError, ValueError):
            return None

    print(f"Checking {len(tasks)} additional, identity-linked publisher profiles", flush=True)
    result = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index, record in enumerate(pool.map(fetch, tasks), 1):
            if record:
                result[record[0]] = record[1]
            if index % 50 == 0 or index == len(tasks):
                print(f"Publisher profiles {index}/{len(tasks)}; photos {len(result)}", flush=True)
    repeated = defaultdict(set)
    for espn, row in result.items():
        repeated[row["fingerprint"]].add(espn)
    placeholders = {espn for group in repeated.values() if len(group) >= 3 for espn in group}
    result = {espn: row for espn, row in result.items() if espn not in placeholders}
    target = ROOT / "data/reference/publisher_portraits.json"
    previous = json.loads(target.read_text(encoding="utf-8"))["players"] if target.exists() else {}
    previous.update(result)
    result = previous
    target.write_text(json.dumps({"players": result}, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(result)} additional verified photos", flush=True)


if __name__ == "__main__":
    main()
