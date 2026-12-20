"""Verified portrait manifests must work without the local reference datasets."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

from backend.player_portraits_snapshot import NAME_PORTRAITS, PLAYER_PORTRAITS
from backend.utils.player_images import get_player_image_url


ROOT = Path(__file__).resolve().parents[1]
FALLBACK = "/assets/players/default-player.svg"


def test_every_catalog_identity_has_a_photo_or_explicit_neutral_avatar():
    report = json.loads((ROOT / "data/reference/player_portraits.json").read_text(encoding="utf-8"))
    assert len(PLAYER_PORTRAITS) == report["catalog_players"]
    assert sum(value != FALLBACK for value in PLAYER_PORTRAITS.values()) == report["players_with_photos"]
    assert all(value == FALLBACK or value.startswith("/assets/players/optimized/v1/")
               and value.endswith("-80.webp") for value in PLAYER_PORTRAITS.values())
    for row in report["unavailable"]:
        assert get_player_image_url(row["name"], player_id=row["id"]) == FALLBACK


def test_portrait_aliases_are_consistent_and_unknown_names_are_not_guessed():
    assert get_player_image_url("JE Root") == get_player_image_url("Joe Root")
    assert get_player_image_url("SR Tendulkar") == get_player_image_url("Sachin Tendulkar")
    assert get_player_image_url("Definitely Not A Registered Cricketer") is None


def test_all_published_portraits_have_a_bounded_webp_master():
    sources = ROOT / "frontend/portrait-sources"
    manifest = json.loads((sources / "index.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    urls = {value for value in PLAYER_PORTRAITS.values() if value != FALLBACK}
    for url in urls:
        stem = Path(url).stem.removesuffix("-80")
        assert stem in manifest["assets"]
    for stem in manifest["assets"]:
        with Image.open(sources / f"{stem}.webp") as image:
            assert image.format == "WEBP"
            assert image.width == image.height
            assert 32 <= image.width <= 416


def test_commons_photos_retain_author_license_source_and_changes():
    sources = ROOT / "frontend/portrait-sources"
    manifest = json.loads((sources / "index.json").read_text(encoding="utf-8"))
    credits = json.loads((sources / "credits.json").read_text(encoding="utf-8"))
    commons = {stem for stem in manifest["assets"] if stem.startswith("commons-")}
    assert {credit["asset"] for credit in credits} == commons
    for credit in credits:
        assert credit["author"] and credit["license"] and credit["changes"]
        assert credit["source"].startswith("https://commons.wikimedia.org/")


def test_portrait_resolver_works_in_serverless_package_without_data_or_csv(tmp_path):
    package = tmp_path / "backend"
    utils = package / "utils"
    utils.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (utils / "__init__.py").write_text("")
    shutil.copy2(ROOT / "backend/player_portraits_snapshot.py", package)
    shutil.copy2(ROOT / "backend/utils/player_images.py", utils)
    expected = get_player_image_url("Joe Root")
    code = f"""
from backend.utils.player_images import get_player_image_url
assert get_player_image_url('Joe Root') == {expected!r}
assert get_player_image_url('JE Root') == {expected!r}
print('portrait metadata loaded without source datasets')
"""
    completed = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
                               env={**os.environ, "PYTHONPATH": str(tmp_path)},
                               capture_output=True, text=True, timeout=20)
    assert completed.returncode == 0, completed.stderr
