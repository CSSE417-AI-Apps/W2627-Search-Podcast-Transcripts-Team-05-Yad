"""Stage 2: Download. For each episode, get the feed's VTT transcript, or the audio if there isn't one.

For each episode in data/{folder_name}/episodes.json:
  has a vtt_url                    ->  data/{folder_name}/raw_transcripts/{filename}.vtt
  no vtt_url, download_audio true  ->  data/{folder_name}/audio/{filename}.{ext}   (Whisper will transcribe it in stage 3)
  no vtt_url, download_audio false ->  not downloaded; counted in the "Audio off" column

download_audio is set for each podcast in podcasts.json. It's false for shows with too much
audio to transcribe (Crypto 101 has about 800 episodes with no VTT). If it's missing, it counts as false.

Never redoes work: an episode is skipped if its transcripts/{filename}.json, its audio, or its VTT
already exists. Stopped halfway (Ctrl-C, laptop asleep)? Run the same command again.

Run from the repo root:
    python phase_0_command_line_search/s2_download.py                      every podcast in podcasts.json
    python phase_0_command_line_search/s2_download.py signals-and-threads  just that podcast
    python phase_0_command_line_search/s2_download.py --limit 2            only 2 episodes in total
    python phase_0_command_line_search/s2_download.py --force              download again, even if already there
"""

import argparse
import http.client
import itertools
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

# Stage 1 already knows where the data lives and how to download a file safely, so reuse it.
# download() saves to {path}.part and renames it only when complete, so a stopped or cut-off download never looks finished.
from s1_discover import DATA_DIR, download, load_podcasts

# The file extension for each audio_type in episodes.json. Anything else falls back to the url's extension.
AUDIO_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


def main():
    """Plan which episodes need downloading, download them, and print a summary."""
    sys.stdout.reconfigure(line_buffering=True)  # show each line right away, even when piped into a log
    args = parse_args()
    started = time.monotonic()
    podcasts = choose_podcasts(args.podcast)
    stats = {}  # folder_name -> counts for the summary table
    jobs_by_podcast = plan_jobs(podcasts, stats, args.force)
    jobs = pick_jobs(jobs_by_podcast, args.limit)
    try:
        run_jobs(jobs, stats)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to carry on where you left off.")
    print_summary(podcasts, stats, time.monotonic() - started)


def parse_args():
    """Read the command-line options."""
    parser = argparse.ArgumentParser(description="Stage 2: download each episode's VTT, or its audio if it has no VTT.")
    parser.add_argument("podcast", nargs="?", help="only this folder_name from podcasts.json (default: all of them)")
    parser.add_argument("--limit", type=int, help="download only this many episodes in total, spread over the podcasts")
    parser.add_argument("--force", action="store_true", help="download again even if the file or transcript already exists")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")
    return args


def choose_podcasts(name):
    """Return the podcasts from podcasts.json, or just `name`. A name that isn't listed stops the script."""
    podcasts = load_podcasts()  # always from podcasts.json, never from the folders in data/
    if name:
        valid = [p["folder_name"] for p in podcasts]
        if name not in valid:
            raise SystemExit(f"'{name}' is not in podcasts.json. Valid names:\n  " + "\n  ".join(valid))
        podcasts = [p for p in podcasts if p["folder_name"] == name]
    return podcasts


def plan_jobs(podcasts, stats, force):
    """Decide what to download. Returns {folder_name: [job, ...]} and fills in `stats`.

    A job is a dict: the podcast's title and folder_name, the episode, "kind" ("vtt" or "audio"),
    the url to download, and the path to save it at.
    """
    jobs_by_podcast = {}
    for podcast in podcasts:
        name = podcast["folder_name"]
        folder = DATA_DIR / name
        episodes_path = folder / "episodes.json"
        if not episodes_path.exists():
            print(f"{podcast['title']}: no episodes.json yet. Run s1_discover.py first.")
            continue
        with open(episodes_path, encoding="utf-8") as f:
            episodes = json.load(f)
        stats[name] = {"episodes": len(episodes), "downloaded": 0, "skipped": 0, "audio_off": 0, "failed": 0, "bytes": 0}
        jobs = jobs_by_podcast[name] = []
        wants_audio = podcast.get("download_audio", False)  # from podcasts.json
        for episode in episodes:
            if not force and already_have(folder, episode["filename"]):
                stats[name]["skipped"] += 1
            elif episode["vtt_url"]:
                path = folder / "raw_transcripts" / f"{episode['filename']}.vtt"
                jobs.append(make_job(podcast, episode, "vtt", episode["vtt_url"], path))
            elif episode["audio_url"] and wants_audio:
                path = folder / "audio" / f"{episode['filename']}{audio_extension(episode)}"
                jobs.append(make_job(podcast, episode, "audio", episode["audio_url"], path))
            elif episode["audio_url"]:
                stats[name]["audio_off"] += 1  # no VTT, and this podcast's audio is turned off
            else:
                print(f"  WARNING: no vtt_url and no audio_url, can't download: {episode['title']}")
                stats[name]["failed"] += 1
    return jobs_by_podcast


def make_job(podcast, episode, kind, url, path):
    """Bundle everything run_jobs() needs to download one file."""
    return {"folder_name": podcast["folder_name"], "title": podcast["title"], "episode": episode,
            "kind": kind, "url": url, "path": path}


def already_have(folder, filename):
    """True if this episode is already done (its transcript JSON) or already downloaded (audio or VTT)."""
    if (folder / "transcripts" / f"{filename}.json").exists():
        return True  # stage 3 finished this episode, so we don't need its audio or VTT at all
    audio = [p for p in (folder / "audio").glob(f"{filename}.*") if p.suffix != ".part"]  # a .part is unfinished
    return bool(audio) or (folder / "raw_transcripts" / f"{filename}.vtt").exists()


def audio_extension(episode):
    """Return the file extension for the episode's audio: from audio_type, else from the url, else ".mp3"."""
    extension = AUDIO_EXTENSIONS.get((episode["audio_type"] or "").lower())
    return extension or Path(urlparse(episode["audio_url"]).path).suffix or ".mp3"


def pick_jobs(jobs_by_podcast, limit):
    """Flatten the jobs into one list. With a limit, take them in turns from each podcast, then cut at the limit."""
    if limit is None:
        return [job for jobs in jobs_by_podcast.values() for job in jobs]
    rounds = itertools.zip_longest(*jobs_by_podcast.values())  # (1st of each podcast), (2nd of each), ...
    in_turns = [job for one_round in rounds for job in one_round if job is not None]
    return in_turns[:limit]


def run_jobs(jobs, stats):
    """Download each job in turn. A failed download is reported and counted, and the run goes on."""
    for number, job in enumerate(jobs, start=1):
        print(f"[{number}/{len(jobs)}] {job['title']}: {job['episode']['title']} ({job['kind']})")
        counts = stats[job["folder_name"]]
        started = time.monotonic()
        try:
            size = download(job["url"], job["path"])
        except (OSError, ValueError, http.client.HTTPException) as e:  # bad url, timeout, connection dropped
            print(f"  FAILED: {e}")
            counts["failed"] += 1
            continue
        counts["downloaded"] += 1
        counts["bytes"] += size
        print(f"  saved {job['path'].relative_to(DATA_DIR)}, {size / 1e6:.1f} MB in {time.monotonic() - started:.0f}s")


def print_summary(podcasts, stats, seconds):
    """Print one row per podcast, then the total run time and how much was downloaded."""
    rows = [(p["folder_name"], *(str(stats[p["folder_name"]][key]) for key in ("episodes", "downloaded", "skipped", "audio_off", "failed")))
            for p in podcasts if p["folder_name"] in stats]
    if not rows:
        return
    headers = ("Podcast", "Episodes", "Downloaded", "Skipped", "Audio off", "Failed")
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    print()
    for row in [headers, *rows]:
        print("  ".join(cell.ljust(widths[0]) if i == 0 else cell.rjust(widths[i]) for i, cell in enumerate(row)))
    total_bytes = sum(s["bytes"] for s in stats.values())
    minutes, secs = divmod(int(seconds), 60)
    print(f"\nTotal run time: {minutes}m {secs}s")
    print(f"Total downloaded: {total_bytes / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
