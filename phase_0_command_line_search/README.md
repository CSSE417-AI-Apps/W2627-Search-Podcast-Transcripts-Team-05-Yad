# Phase 0: command line search

Run every script from the repo root.

## Stage 1: `s1_discover.py`

Downloads each podcast's RSS feed and lists its episodes in `data/{folder_name}/episodes.json`.

```
python phase_0_command_line_search/s1_discover.py
```

## Stage 2: `s2_download.py`

For each episode in `episodes.json`:

- If it has a `vtt_url`, saves the VTT to `data/{folder_name}/raw_transcripts/{filename}.vtt`.
- Otherwise, if the podcast has `"download_audio": true` in `podcasts.json`, saves the audio to `data/{folder_name}/audio/{filename}.{ext}` (the extension comes from `audio_type`, for example `audio/mpeg` is `.mp3`).
- Otherwise downloads nothing, and counts the episode under "Audio off".

### Audio on or off: `download_audio`

Every podcast in `data/podcasts.json` has `"download_audio": true` or `false`. Audio is only for episodes with no VTT, and stage 3 has to transcribe it with Whisper, which takes a long time. So we turn it off for shows with too much of it: Crypto 101 has about 800 old episodes with no VTT (over 500 hours, about 31 GB). Its VTTs are still downloaded. A podcast without `download_audio` counts as `false`.

It never redoes work. It skips an episode if `transcripts/{filename}.json`, the audio, or the VTT already exists. The podcasts always come from `data/podcasts.json`.

### Options

| Option | What it does |
|---|---|
| `podcast` (optional, first) | Only this `folder_name` from `podcasts.json`. A name that isn't listed prints the valid names and stops. With no name, every podcast is downloaded. |
| `--limit N` | Download only `N` episodes in total, taken in turns from each podcast. |
| `--force` | Download again even if the file or the transcript already exists. Not for everyday use: it redownloads everything. |

### Examples

```
# Every podcast in podcasts.json
python phase_0_command_line_search/s2_download.py

# One podcast
python phase_0_command_line_search/s2_download.py signals-and-threads

# Try it small first: 2 episodes in total
python phase_0_command_line_search/s2_download.py signals-and-threads --limit 2

# Download one podcast again from scratch
python phase_0_command_line_search/s2_download.py signals-and-threads --force
```

At the end it prints a table (episodes, downloaded, skipped, audio off, failed per podcast), the total run time and the total GB downloaded.

A failed download is counted and the run goes on. Run the same command again to retry it: finished files are skipped. That includes a download cut off partway (the server sent fewer bytes than it promised): it counts as failed, not finished, so the next run tries it again.

### Long runs (hours of audio)

Plug in and start it, then walk away. If it stops, run the same command again.

**Mac:** `caffeinate -i` keeps the Mac awake until the command ends. Leave the lid open.

```
caffeinate -i python phase_0_command_line_search/s2_download.py signals-and-threads
```

**Windows (PowerShell):** first set Settings, System, Power, sleep when plugged in, to Never (set it back afterward). Then:

```
python phase_0_command_line_search/s2_download.py signals-and-threads
```
