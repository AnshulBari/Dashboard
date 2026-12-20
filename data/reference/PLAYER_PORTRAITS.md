# Player portraits

`player_portraits.json` records the photo sources that were actually downloaded
and decoded, plus players for whom no photo was available. An external player ID
alone does not prove that a headshot exists.

The source job uses Crease's Cricsheet Register identity mappings and verified
ICC IDs. Existing curated photos are retained. It checks ESPN's public headshot
CDN and, where available, the public image transformation used on ICC profile
pages. It skips missing images, access errors, and generic placeholder images.
Namesakes without an unambiguous identity retain a neutral avatar.

Additional publisher portraits use Cricbuzz links explicitly bound to the same
Cricinfo ID in published Wikidata references or the Cricsheet Register. The
source job reads the selected profile's own headshot field and filters repeated
generic silhouettes. It never assigns a photo by a guessed name match.

Openly licensed Commons portraits supplement the official sources using an
exact Wikidata Cricinfo ID (P2697) match. File pages, authors, licenses and resize
changes are retained and shown at `/photo-credits.html`.

## Refresh

```powershell
python -m pip install -r scripts/requirements-images.txt
python scripts/build_player_portraits.py
python scripts/fetch_commons_portraits.py
python scripts/fetch_publisher_portraits.py
python scripts/build_player_portraits.py
```

The resumable download cache is stored in the operating system's temporary
directory. HTTP 404 results are cached for 14 days; a rate limit stops new
downloads. Original remote files are not deployed.

The 27 pre-existing curated originals are preserved under
`data/reference/portrait-originals/`, outside the public assets and deployment.

The job writes bounded WebP masters under `frontend/portrait-sources/` and
`backend/player_portraits_snapshot.py`. The Python snapshot is an explicit
runtime import so image mappings work even though Vercel excludes `data/`.

## Delivery

`npm run build` and `npm run dev` generate WebP images with widths of 24, 40, 48,
80, 96, 112, 144, 160, 208, 224, 288 and 416 pixels. `PlayerPortrait` selects only
the appropriate sizes for its position and device pixel density. Width and
height attributes reserve layout space; offscreen thumbnails load lazily and
decode asynchronously.

Generated variants are not committed or uploaded as source files. Vercel builds
them from the committed WebP masters. They are static assets with content-hashed
names and one-year immutable caching. There are no per-view image transformations
or third-party image requests in the browser. Increment the recipe version if
changing the resize/encoding settings so immutable URLs cannot reuse old output.

The shared SVG avatar is deliberately neutral and is used when a real photo
is unavailable. It does not impersonate or invent a player's appearance.
