"""Display metadata for the curated catalogue and its sample items."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ART_DIRECTORY = Path(__file__).resolve().parent / "static" / "catalogue-art"
with (ART_DIRECTORY / "index.json").open(encoding="utf-8") as file:
    ARTWORK = json.load(file)

NASA_ART = {
    "real-nasa-launching-into-space": ("launching-into-space.jpg", 164),
    "real-nasa-nebula": ("nebula.jpg", 168),
    "real-nasa-eclipse-snap": ("eclipse-snap.png", 126),
    "real-nasa-water": ("water.png", 84),
    "real-nasa-blue-sky": ("blue-sky.gif", 168),
}


def catalogue_display(item):
    metadata = item["metadata"]
    url = urlsplit(item["url"])
    host = url.hostname
    item_id = item["id"]
    kind = item["kind"]
    fallback = f"/static/{kind}-art.png"
    artwork = fallback
    provider = None
    record_id = None
    duration = metadata.get("duration_label")
    if item_id in NASA_ART and host == "spaceplace.nasa.gov":
        filename, seconds = NASA_ART[item_id]
        artwork = f"https://spaceplace.nasa.gov/resources/icons/{filename}"
        provider, record_id = "NASA Space Place", url.path.strip("/").split("/")[0]
        duration = duration or f"{seconds // 60} min {seconds % 60:02} sec"
    elif host == "www.youtube.com":
        provider = metadata.get("source_label") or "YouTube"
        record_id = parse_qs(url.query).get("v", [None])[0]
        if record_id and len(record_id) == 11 and all(c.isascii() and (c.isalnum() or c in "_-") for c in record_id):
            artwork = f"https://i.ytimg.com/vi/{record_id}/hqdefault.jpg"
    elif host == "openlibrary.org":
        provider = "Open Library"
        record_id = metadata.get("source_id")
        cover_id = metadata.get("cover_id")
        if type(cover_id) is int and cover_id > 0:
            artwork = f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg?default=false"
    elif host == "www.gutenberg.org":
        provider = "Project Gutenberg"
        record_id = url.path.rsplit("/", 1)[-1]
        if record_id.isascii() and record_id.isdigit():
            artwork = f"https://www.gutenberg.org/cache/epub/{record_id}/pg{record_id}.cover.medium.jpg"
    elif host == "www.penguinrandomhouse.com" and metadata.get("isbn"):
        provider, record_id = "Penguin Random House", metadata["isbn"]
        artwork = f"https://images.penguinrandomhouse.com/cover/{record_id}"
    elif item_id == "real-wild-robot" and host == "www.hachettebookgroup.com":
        provider, record_id = "Hachette Book Group", metadata.get("isbn")
        artwork = "https://www.hachettebookgroup.com/wp-content/uploads/2026/11/9780316581097.jpg?w=441"
    elif host:
        provider = host

    local = ARTWORK.get(item_id)
    if local and not metadata.get("use_source_artwork"):
        artwork = "/static/catalogue-art/" + local["image"]
        fallback = "/static/catalogue-art/" + local["illustration"]

    return {
        "artwork": artwork, "fallback": fallback, "provider": provider,
        "record_id": record_id, "duration": duration,
    }
