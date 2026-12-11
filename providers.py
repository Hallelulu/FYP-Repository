"""Live metadata lookup for the moderation workflow."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
WORK_ID = re.compile(r"(?:/works/)?(OL[0-9]+W)")


class LookupFailure(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provider_json(endpoint, params):
    request = Request(
        endpoint + "?" + urlencode(params),
        headers={"Accept": "application/json", "User-Agent": "ChatterBox/1.0 (FYP educational catalogue)"},
    )
    try:
        with build_opener(NoRedirect).open(request, timeout=7) as response:
            payload = response.read(256_001)
        result = json.loads(payload) if len(payload) <= 256_000 else None
        if not isinstance(result, dict):
            raise LookupFailure("The provider returned an unexpected response.")
        return result
    except HTTPError as error:
        if error.code == 404:
            return {}
        raise LookupFailure("The provider could not complete the lookup. Try again later.") from None
    except (OSError, URLError, ValueError):
        raise LookupFailure("The provider is unavailable. Try again later or add the item manually.") from None


def strings(value):
    return [part.strip() for part in value if isinstance(part, str) and part.strip()] if isinstance(value, list) else []


def clean(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def books(query):
    isbn = re.sub(r"[\s-]", "", query)
    search = {"isbn": isbn} if re.fullmatch(r"(?:[0-9]{9}[0-9Xx]|[0-9]{13})", isbn) else {"title": query}
    records = provider_json("https://openlibrary.org/search.json", search | {
        "limit": 5,
        "fields": "key,title,author_name,first_publish_year,cover_i,first_sentence",
    })
    items = []
    for record in records.get("docs", []):
        if not isinstance(record, dict):
            continue
        match = WORK_ID.fullmatch(str(record.get("key", "")))
        title = clean(record.get("title"), 150)
        if not title or not match:
            continue
        work = match[1]
        cover = record.get("cover_i")
        year = record.get("first_publish_year")
        items.append({
            "kind": "book",
            "title": title,
            "description": clean(" ".join(strings(record.get("first_sentence"))), 600),
            "url": "https://openlibrary.org/works/" + work,
            "metadata": {
                "source": "openlibrary", "source_id": work,
                "author": clean(", ".join(strings(record.get("author_name"))), 150),
                "published_year": year if type(year) is int and 0 < year <= 2100 else None,
                "cover_id": cover if type(cover) is int and cover > 0 else None,
            },
        })
    return items


def youtube_id(value):
    if VIDEO_ID.fullmatch(value):
        return value
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        raise ValueError("Enter a YouTube video link or 11-character video ID.")
    if parsed.hostname == "youtu.be":
        identifier = parsed.path.strip("/")
    elif parsed.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if parsed.path == "/watch":
            identifier = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/")):
            identifier = parsed.path.split("/")[-1]
        else:
            identifier = ""
    else:
        identifier = ""
    if not VIDEO_ID.fullmatch(identifier):
        raise ValueError("Enter a YouTube video link or 11-character video ID.")
    return identifier


def duration_label(value):
    match = re.fullmatch(r"PT(?:(\d{1,3})H)?(?:(\d{1,3})M)?(?:(\d{1,3})S)?", value or "")
    if not match or not any(match.groups()):
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return f"{hours * 60 + minutes} min {seconds:02} sec"


def videos(query, api_key=None):
    identifier = youtube_id(query)
    source_url = "https://www.youtube.com/watch?v=" + identifier
    metadata = {"source": "youtube", "source_id": identifier}
    description = ""
    if api_key:
        result = provider_json("https://www.googleapis.com/youtube/v3/videos", {
            "id": identifier, "part": "snippet,contentDetails", "key": api_key,
        })
        entries = result.get("items", [])
        if not entries:
            return []
        video = entries[0]
        snippet = video.get("snippet", {})
        details = video.get("contentDetails", {})
        title = clean(snippet.get("title"), 150)
        description = clean(snippet.get("description"), 600)
        date = snippet.get("publishedAt", "")
        metadata.update(
            source_label="YouTube Data API v3",
            channel=clean(snippet.get("channelTitle"), 150),
            published_year=int(date[:4]) if re.match(r"^[0-9]{4}-", date) else None,
            duration_label=duration_label(details.get("duration")),
        )
    else:
        result = provider_json("https://www.youtube.com/oembed", {"url": source_url, "format": "json"})
        title = clean(result.get("title"), 150)
        metadata.update(source_label="YouTube oEmbed", channel=clean(result.get("author_name"), 150))
    if not title:
        return []
    return [{
        "kind": "video", "title": title, "description": description, "url": source_url, "metadata": metadata,
    }]
