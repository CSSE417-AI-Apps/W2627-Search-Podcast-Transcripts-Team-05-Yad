"""Stage 1: Discovery. Download each podcast's RSS feed, then list its episodes.

For each podcast in data/podcasts.json:
  fetch_feeds()  saves the feed as data/{folder_name}/feed.xml (the server's exact bytes)
  parse_feeds()  reads each saved feed.xml (no network) and writes
                 data/{folder_name}/show.json and data/{folder_name}/episodes.json

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
    python phase_0_command_line_search/s1_discover.py --podcast crypto-101

To re-parse the saved feeds without downloading them again, comment out fetch_feeds() in main().
"""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# The repo root is one folder up from this file, so the script works from any folder.
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PODCASTS_FILE = DATA_DIR / "podcasts.json"
FEED_FILENAME = "feed.xml"
USER_AGENT = "podcast-transcript-search/0.1 (CSSE 417 class project)"
TIMEOUT_SECONDS = 60

# ElementTree stores a tag like <itunes:image> as "{http://www.itunes.com/dtds/podcast-1.0.dtd}image".
# Passing this dict to find() lets us write "itunes:image" instead.
NAMESPACES = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "podcast": "https://podcastindex.org/namespace/1.0",
}


def main():
    """Download every feed, then turn every saved feed into show.json and episodes.json."""
    args = parse_args()
    podcasts = load_podcasts(args.podcast)
    fetch_feeds(podcasts)  # comment out to re-parse the saved feed.xml files without downloading
    parse_feeds(podcasts)


def parse_args():
    """Read the command-line options."""
    parser = argparse.ArgumentParser(description="Stage 1: download RSS feeds and list each podcast's episodes.")
    parser.add_argument("--podcast", help="only this folder_name from data/podcasts.json")
    return parser.parse_args()


def load_podcasts(only=None):
    """Return the podcasts in podcasts.json, or just the one whose folder_name is `only`."""
    with open(PODCASTS_FILE, encoding="utf-8") as f:
        podcasts = json.load(f)
    if only:
        podcasts = [p for p in podcasts if p["folder_name"] == only]
        if not podcasts:
            raise SystemExit(f"No podcast with folder_name '{only}' in {PODCASTS_FILE}")
    return podcasts


def fetch_feeds(podcasts):
    """Download each podcast's feed and save it as feed.xml. A failed feed is reported and skipped."""
    for podcast in podcasts:
        feed_path = DATA_DIR / podcast["folder_name"] / FEED_FILENAME
        print(f"Fetching {podcast['title']}")
        try:
            size = download(podcast["feed_url"], feed_path)
        except OSError as e:  # urllib's URLError, HTTPError and timeouts are all OSErrors
            print(f"  FAILED: {e}")
            continue
        print(f"  saved {size:,} bytes")


def download(url, path):
    """Save url to {path}.part, then rename it to path once complete. Returns the byte count.

    Renaming at the end means a crash halfway never leaves a half-written file.
    Raises OSError if the server sends fewer bytes than it promised (the connection dropped).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(path.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        expected_size = response.headers.get("Content-Length")  # the size the server promised, if it said
        with open(part_path, "wb") as f:
            shutil.copyfileobj(response, f)
    # If the connection drops early, copyfileobj() just stops, with no error. So check the size ourselves,
    # before the rename: otherwise a cut-off file would get the finished name and never be downloaded again.
    actual_size = part_path.stat().st_size
    if expected_size is not None and actual_size != int(expected_size):
        raise OSError(f"download cut off: got {actual_size:,} of {int(expected_size):,} bytes")
    os.replace(part_path, path)
    return path.stat().st_size


def parse_feeds(podcasts):
    """Read each saved feed.xml (no network) and write show.json and episodes.json next to it."""
    for podcast in podcasts:
        folder = DATA_DIR / podcast["folder_name"]
        feed_path = folder / FEED_FILENAME
        if not feed_path.exists():
            print(f"Skipping {podcast['title']}: no {FEED_FILENAME} yet")
            continue
        channel = ET.parse(feed_path).getroot().find("channel")
        show = parse_show(channel)
        episodes = parse_episodes(channel)
        write_json(show, folder / "show.json")
        write_json(episodes, folder / "episodes.json")
        with_vtt = sum(1 for e in episodes if e["vtt_url"])
        print(f"Parsed {show['title']}: {len(episodes)} episodes ({with_vtt} with VTT)")


def parse_show(channel):
    """Return the show's title, description, image and link from the feed's <channel>."""
    description = channel.findtext("description") or channel.findtext("itunes:summary", "", NAMESPACES)
    # Prefer <itunes:image>: Apple requires big square art. The RSS <image> is often tiny.
    itunes_image = channel.find("itunes:image", NAMESPACES)
    image = (itunes_image.get("href") if itunes_image is not None else None) or channel.findtext("image/url")
    return {
        "title": (channel.findtext("title") or "").strip(),
        "description": html_to_text(description),
        "image": image,
        "link": (channel.findtext("link") or "").strip(),
    }


def parse_episodes(channel):
    """Return every episode in the <channel> as a dict, oldest first.

    Skips trailers, and episodes with a missing or duplicate guid (with a warning),
    because each episode's filename comes from its guid and must be unique.
    """
    episodes = []
    seen_guids = set()
    trailers = 0
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        if item.findtext("itunes:episodeType", "", NAMESPACES).strip() == "trailer":
            trailers += 1
            continue
        guid = (item.findtext("guid") or "").strip()
        if not guid:
            print(f"  WARNING: skipping episode with no guid: {title}")
            continue
        if guid in seen_guids:
            print(f"  WARNING: skipping episode with duplicate guid {guid}: {title}")
            continue
        seen_guids.add(guid)

        published = parse_pub_date(item.findtext("pubDate"))
        enclosure = item.find("enclosure")
        if enclosure is None:
            print(f"  WARNING: no audio (<enclosure>) for: {title}")
        episodes.append({
            "guid": guid,
            "filename": episode_filename(guid),
            "title": title,
            "date": published.date().isoformat() if published else None,
            "description": html_to_text(item.findtext("description") or ""),
            "audio_url": enclosure.get("url") if enclosure is not None else None,
            "audio_type": enclosure.get("type") if enclosure is not None else None,
            "duration_seconds": parse_duration(item.findtext("itunes:duration", None, NAMESPACES)),
            "vtt_url": find_vtt_url(item),
            "_published": published,  # full timestamp, only for sorting; removed below
        })
    if trailers:
        print(f"  skipped {trailers} trailer(s)")

    # Feeds list newest first; we want oldest first. Episodes with no date go first.
    oldest = parse_pub_date("Thu, 01 Jan 1970 00:00:00 +0000")
    episodes.sort(key=lambda e: e["_published"] or oldest)
    for episode in episodes:
        del episode["_published"]
    return episodes


def episode_filename(guid):
    """Return a 16-character name for an episode's files, the same on every run and every computer.

    It's a hash of the guid, which never changes even when the title is edited.
    Uses hashlib, not Python's hash(), which gives a different answer each time Python starts.
    """
    return hashlib.blake2b(guid.encode("utf-8"), digest_size=8).hexdigest()


def parse_pub_date(text):
    """Convert an RSS <pubDate> ("Thu, 03 Dec 2026 05:00:00 -0500") to a datetime, or None."""
    if not text or not text.strip():
        return None
    try:
        published = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None
    if published.tzinfo is None:  # "-0000" means "time zone unknown"; call it UTC so dates compare
        published = published.replace(tzinfo=timezone.utc)
    return published


def parse_duration(text):
    """Convert an <itunes:duration> ("4536", "15:55" or "00:15:55") to whole seconds, or None."""
    if not text or not text.strip():
        return None
    try:
        seconds = 0
        for part in text.strip().split(":"):
            seconds = seconds * 60 + float(part)
        return int(seconds)
    except ValueError:
        return None


def find_vtt_url(item):
    """Return the url of the item's <podcast:transcript type="text/vtt">, or None."""
    for transcript in item.findall("podcast:transcript", NAMESPACES):
        if transcript.get("type") == "text/vtt":
            return transcript.get("url")
    return None


def html_to_text(text):
    """Strip HTML tags, keeping paragraph and line breaks as newlines."""
    text = re.sub(r"<br\s*/?>|</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def write_json(data, path):
    """Write data as pretty-printed UTF-8 JSON, so it's readable in git diffs."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    main()
