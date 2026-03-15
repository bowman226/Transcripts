#!/usr/bin/env python3
from __future__ import annotations

import argparse
import bisect
import re
from dataclasses import dataclass
from pathlib import Path

import requests
from yt_dlp import YoutubeDL

import youtube_bilingual_transcript as ybt


DIVIDER_RE = re.compile(r"^-{10,}\+-{10,}$")
TIMESTAMP_RE = re.compile(r"^\[(\d{2}:\d{2}(?::\d{2})?)\]\s*(.*)$")


@dataclass
class ExistingEntry:
    start_seconds: float
    english_text: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Repair a bilingual transcript by replacing the left column with Spanish subtitles."
    )
    parser.add_argument("--url", required=True, help="YouTube URL")
    parser.add_argument("--existing", required=True, help="Existing bilingual transcript file")
    parser.add_argument("--out", required=True, help="Output file path")
    parser.add_argument(
        "--left-track",
        default="es-ES",
        help="Subtitle language code to use for the left column. Default: es-ES",
    )
    return parser.parse_args()


def parse_existing_entries(path: Path) -> list[ExistingEntry]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    groups: list[list[str]] = []
    current: list[str] = []
    in_table = False

    for line in lines:
        if DIVIDER_RE.match(line):
            if in_table:
                groups.append(current)
                current = []
            else:
                in_table = True
            continue
        if in_table:
            current.append(line)

    entries: list[ExistingEntry] = []
    for group in groups:
        if not group:
            continue
        left_parts: list[str] = []
        right_parts: list[str] = []
        for line in group:
            if " | " not in line:
                continue
            left, right = line.split(" | ", 1)
            left_parts.append(left.strip())
            right_parts.append(right.strip())
        left_text = " ".join(part for part in left_parts if part).strip()
        right_text = " ".join(part for part in right_parts if part).strip()
        match = TIMESTAMP_RE.match(left_text)
        if not match:
            continue
        entries.append(
            ExistingEntry(
                start_seconds=parse_compact_timestamp(match.group(1)),
                english_text=right_text,
            )
        )
    return entries


def parse_compact_timestamp(value: str) -> float:
    parts = [int(part) for part in value.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return minutes * 60 + seconds
    hours, minutes, seconds = parts
    return hours * 3600 + minutes * 60 + seconds


def fetch_subtitle_segments(url: str, subtitle_language: str) -> tuple[dict, list[ybt.TranscriptSegment]]:
    ydl = YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True})
    info = ydl.extract_info(url, download=False)
    subtitles = info.get("subtitles") or {}

    track = subtitles.get(subtitle_language)
    if not track:
        for key, formats in subtitles.items():
            if ybt.base_language(key) == ybt.base_language(subtitle_language):
                track = formats
                subtitle_language = key
                break
    if not track:
        raise RuntimeError(f"Subtitle track '{subtitle_language}' not found.")

    chosen = ybt.choose_subtitle_format(track)
    if not chosen or not chosen.get("url"):
        raise RuntimeError(f"No downloadable subtitle format found for '{subtitle_language}'.")

    response = requests.get(chosen["url"], timeout=120)
    response.raise_for_status()
    segments = ybt.dedupe_and_merge_segments(
        ybt.parse_caption_bytes(response.content, chosen.get("ext", "json3"))
    )
    return info, segments


def align_english(
    spanish_segments: list[ybt.TranscriptSegment], existing_entries: list[ExistingEntry]
) -> None:
    exact_map: dict[str, list[int]] = {}
    for index, entry in enumerate(existing_entries):
        key = ybt.compact_timestamp(entry.start_seconds)
        exact_map.setdefault(key, []).append(index)

    used: set[int] = set()
    starts = [entry.start_seconds for entry in existing_entries]

    for segment in spanish_segments:
        start = segment.start_seconds or 0.0
        exact_key = ybt.compact_timestamp(start)
        chosen_index: int | None = None

        for candidate in exact_map.get(exact_key, []):
            if candidate not in used:
                chosen_index = candidate
                break

        if chosen_index is None:
            pos = bisect.bisect_left(starts, start)
            search_order: list[int] = []
            for offset in range(0, 4):
                left = pos - offset
                right = pos + offset
                if 0 <= left < len(existing_entries):
                    search_order.append(left)
                if 0 <= right < len(existing_entries) and right != left:
                    search_order.append(right)
            best_distance = None
            for candidate in search_order:
                if candidate in used:
                    continue
                distance = abs(existing_entries[candidate].start_seconds - start)
                if best_distance is None or distance < best_distance:
                    best_distance = distance
                    chosen_index = candidate

        if chosen_index is None:
            segment.english_text = ""
            continue

        used.add(chosen_index)
        segment.english_text = existing_entries[chosen_index].english_text


def main() -> int:
    args = parse_args()
    existing_path = Path(args.existing)
    out_path = Path(args.out)

    existing_entries = parse_existing_entries(existing_path)
    if not existing_entries:
        raise RuntimeError("No English transcript rows found in the existing file.")

    info, spanish_segments = fetch_subtitle_segments(args.url, args.left_track)
    if not spanish_segments:
        raise RuntimeError("No Spanish subtitle segments were found.")

    align_english(spanish_segments, existing_entries)
    for segment in spanish_segments:
        segment.display_text = segment.source_text

    metadata = ybt.VideoMetadata(
        title=info.get("title") or "YouTube Video",
        url=info.get("webpage_url") or args.url,
        duration_seconds=info.get("duration"),
        source_language=args.left_track,
    )
    output = ybt.render_text(
        metadata=metadata,
        segments=spanish_segments,
        source_kind=f"manual_captions:{args.left_track}",
        include_timestamps=True,
        column_width=56,
        left_language="es",
    )
    ybt.write_output(out_path, output)
    print(str(out_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
