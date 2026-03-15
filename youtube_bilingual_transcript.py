#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

import requests
from deep_translator import GoogleTranslator
from faster_whisper import WhisperModel
from yt_dlp import YoutubeDL


TIMESTAMP_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}\.\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}\.\d{3})"
)
HTML_TAG_RE = re.compile(r"<[^>]+>")
INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1F]')


@dataclass
class VideoMetadata:
    title: str
    url: str
    duration_seconds: int | None
    source_language: str | None


@dataclass
class TranscriptSegment:
    start_seconds: float | None
    end_seconds: float | None
    source_text: str
    display_text: str = ""
    english_text: str = ""
    source_kind: str = ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Create a bilingual transcript text file from a YouTube URL, using "
            "captions first and speech-to-text as a fallback."
        )
    )
    parser.add_argument("--url", required=True, help="YouTube video URL")
    parser.add_argument(
        "--out",
        help="Optional output text file path. Defaults to the Desktop with a sanitized video title.",
    )
    parser.add_argument(
        "--timestamps",
        choices=("auto", "on", "off"),
        default="auto",
        help="Include timestamps in the source column.",
    )
    parser.add_argument(
        "--column-width",
        type=int,
        default=56,
        help="Wrapped width for each transcript column.",
    )
    parser.add_argument(
        "--model",
        default="small",
        help="Whisper model size for the transcription fallback. Example: tiny, base, small.",
    )
    parser.add_argument(
        "--left-language",
        default="source",
        help=(
            "Language for the left transcript column. Use 'source' to keep the original "
            "caption/transcription language, or a language code like 'es'."
        ),
    )
    return parser


def sanitize_filename(value: str) -> str:
    cleaned = INVALID_FILENAME_RE.sub("", value).strip().rstrip(".")
    return cleaned or "youtube_transcript"


def desktop_output_path(title: str) -> Path:
    return Path.home() / "Desktop" / f"{sanitize_filename(title)}_bilingual_transcript.txt"


def seconds_to_timestamp(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def compact_timestamp(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total_seconds = max(0, int(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def clean_caption_text(value: str) -> str:
    value = html.unescape(value)
    value = HTML_TAG_RE.sub("", value)
    value = value.replace("\u200b", " ").replace("\n", " ")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def extract_video_info(url: str) -> dict:
    options = {
        "quiet": True,
        "skip_download": True,
        "no_warnings": True,
        "extract_flat": False,
    }
    options.update(get_js_runtime_options())
    with YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


def base_language(code: str | None) -> str | None:
    if not code:
        return None
    return code.split("-")[0].split("_")[0].lower()


def preferred_language_order(info: dict, sources: dict[str, list[dict]]) -> list[str]:
    ordered: list[str] = []
    for candidate in (
        info.get("language"),
        info.get("release_language"),
        info.get("original_language"),
    ):
        if candidate:
            ordered.append(candidate)
            base = base_language(candidate)
            if base and base not in ordered:
                ordered.append(base)

    for key in sources:
        base = base_language(key)
        if key not in ordered:
            ordered.append(key)
        if base and base not in ordered:
            ordered.append(base)

    return ordered


def choose_subtitle_format(formats: list[dict]) -> dict | None:
    preferred_exts = ("vtt", "json3", "srv3", "ttml")
    for ext in preferred_exts:
        for item in formats:
            if item.get("ext") == ext and item.get("url"):
                return item
    for item in formats:
        if item.get("url"):
            return item
    return None


def select_caption_track(info: dict) -> tuple[dict | None, str | None, str | None]:
    subtitles = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}

    for source_kind, source_map in (("manual_captions", subtitles), ("auto_captions", automatic)):
        if not source_map:
            continue
        order = preferred_language_order(info, source_map)
        for preferred in order:
            if preferred in source_map:
                chosen = choose_subtitle_format(source_map[preferred])
                if chosen:
                    return chosen, preferred, source_kind
            for key, formats in source_map.items():
                if base_language(key) == preferred:
                    chosen = choose_subtitle_format(formats)
                    if chosen:
                        return chosen, key, source_kind
    return None, None, None


def download_url_to_bytes(url: str) -> bytes:
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    return response.content


def parse_vtt(content: str) -> list[TranscriptSegment]:
    segments: list[TranscriptSegment] = []
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        match = TIMESTAMP_RE.match(line)
        if not match:
            i += 1
            continue

        start = parse_timestamp(match.group("start"))
        end = parse_timestamp(match.group("end"))
        i += 1
        text_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            text_lines.append(lines[i].rstrip())
            i += 1
        text = clean_caption_text(" ".join(text_lines))
        if text:
            segments.append(
                TranscriptSegment(
                    start_seconds=start,
                    end_seconds=end,
                    source_text=text,
                )
            )
        i += 1
    return segments


def parse_json3(content: str) -> list[TranscriptSegment]:
    payload = json.loads(content)
    segments: list[TranscriptSegment] = []
    for event in payload.get("events", []):
        if "segs" not in event:
            continue
        raw_text = "".join(part.get("utf8", "") for part in event["segs"])
        text = clean_caption_text(raw_text)
        if not text:
            continue
        start_ms = event.get("tStartMs")
        duration_ms = event.get("dDurationMs")
        start_seconds = (start_ms / 1000.0) if start_ms is not None else None
        end_seconds = None
        if start_ms is not None and duration_ms is not None:
            end_seconds = (start_ms + duration_ms) / 1000.0
        segments.append(
            TranscriptSegment(
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                source_text=text,
            )
        )
    return segments


def parse_timestamp(value: str) -> float:
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_caption_bytes(content: bytes, ext: str) -> list[TranscriptSegment]:
    text = content.decode("utf-8-sig", errors="replace")
    if ext == "vtt":
        return parse_vtt(text)
    if ext == "json3":
        return parse_json3(text)
    if ext in {"srv1", "srv2", "srv3"}:
        return parse_srv(content)
    if ext == "ttml":
        return parse_ttml(text)
    raise ValueError(f"Unsupported caption format: {ext}")


def parse_ttml(content: str) -> list[TranscriptSegment]:
    paragraph_re = re.compile(
        r'<p[^>]*begin="(?P<begin>[^"]+)"[^>]*end="(?P<end>[^"]+)"[^>]*>(?P<text>.*?)</p>',
        re.DOTALL,
    )
    segments: list[TranscriptSegment] = []
    for match in paragraph_re.finditer(content):
        text = clean_caption_text(match.group("text"))
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start_seconds=parse_ttml_time(match.group("begin")),
                end_seconds=parse_ttml_time(match.group("end")),
                source_text=text,
            )
        )
    return segments


def parse_srv(content: bytes) -> list[TranscriptSegment]:
    root = ET.fromstring(content.decode("utf-8-sig", errors="replace"))
    segments: list[TranscriptSegment] = []
    for paragraph in root.findall(".//p"):
        raw_text = "".join(paragraph.itertext())
        text = clean_caption_text(raw_text)
        if not text:
            continue
        start_ms = paragraph.attrib.get("t")
        duration_ms = paragraph.attrib.get("d")
        start_seconds = int(start_ms) / 1000.0 if start_ms is not None else None
        end_seconds = None
        if start_ms is not None and duration_ms is not None:
            end_seconds = (int(start_ms) + int(duration_ms)) / 1000.0
        segments.append(
            TranscriptSegment(
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                source_text=text,
            )
        )
    return segments


def parse_ttml_time(value: str) -> float | None:
    match = re.match(r"(?:(\d+):)?(\d{2}):(\d{2})(?:\.(\d+))?", value)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    fraction = match.group(4) or "0"
    millis = int(fraction.ljust(3, "0")[:3])
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def dedupe_and_merge_segments(segments: Iterable[TranscriptSegment]) -> list[TranscriptSegment]:
    merged: list[TranscriptSegment] = []
    buffer: TranscriptSegment | None = None
    for segment in segments:
        text = clean_caption_text(segment.source_text)
        if not text:
            continue
        segment.source_text = text

        if merged and merged[-1].source_text == text:
            merged[-1].end_seconds = segment.end_seconds or merged[-1].end_seconds
            continue

        if buffer is None:
            buffer = TranscriptSegment(
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                source_text=text,
                source_kind=segment.source_kind,
            )
            continue

        combined = f"{buffer.source_text} {text}".strip()
        gap = None
        if buffer.end_seconds is not None and segment.start_seconds is not None:
            gap = segment.start_seconds - buffer.end_seconds
        should_merge = (
            len(buffer.source_text) < 60
            and len(combined) <= 180
            and (gap is None or gap <= 1.25)
            and not re.search(r"[.!?][\"']?$", buffer.source_text)
        )
        if should_merge:
            buffer.source_text = combined
            buffer.end_seconds = segment.end_seconds or buffer.end_seconds
            continue

        merged.append(buffer)
        buffer = TranscriptSegment(
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            source_text=text,
            source_kind=segment.source_kind,
        )

    if buffer is not None:
        merged.append(buffer)
    return merged


def download_audio(url: str, working_dir: Path) -> Path:
    output_template = str(working_dir / "audio.%(ext)s")
    options = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }
    options.update(get_js_runtime_options())
    with YoutubeDL(options) as ydl:
        ydl.download([url])
    audio_path = working_dir / "audio.mp3"
    if not audio_path.exists():
        matches = list(working_dir.glob("audio.*"))
        if not matches:
            raise FileNotFoundError("Unable to find downloaded audio for transcription fallback.")
        audio_path = matches[0]
    return audio_path


def transcribe_audio(audio_path: Path, model_size: str) -> tuple[list[TranscriptSegment], str | None]:
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    raw_segments, info = model.transcribe(str(audio_path), beam_size=5, vad_filter=True)
    segments: list[TranscriptSegment] = []
    for segment in raw_segments:
        text = clean_caption_text(segment.text)
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start_seconds=segment.start,
                end_seconds=segment.end,
                source_text=text,
                source_kind="asr",
            )
        )
    return segments, getattr(info, "language", None)


def translate_texts(texts: list[str], target_language: str, batch_size: int = 40) -> list[str]:
    if not texts:
        return []

    translator = GoogleTranslator(source="auto", target=target_language)
    translated: list[str] = []
    for start in range(0, len(texts), batch_size):
        chunk = texts[start : start + batch_size]
        try:
            result = translator.translate_batch(chunk)
        except Exception:
            result = None

        if isinstance(result, list) and len(result) == len(chunk):
            translated.extend(item or "" for item in result)
            continue

        for text in chunk:
            try:
                translated.append(translator.translate(text) or "")
            except Exception:
                translated.append("[translation failed]")
    return translated


def populate_display_text(
    segments: list[TranscriptSegment],
    source_language: str | None,
    left_language: str,
) -> None:
    normalized_left = left_language.strip().lower()
    source_base = base_language(source_language)
    if normalized_left == "source" or normalized_left == (source_base or ""):
        for segment in segments:
            segment.display_text = segment.source_text
        return

    translated = translate_texts([segment.source_text for segment in segments], normalized_left)
    for segment, text in zip(segments, translated):
        segment.display_text = text


def translate_segments(segments: list[TranscriptSegment], source_language: str | None) -> None:
    base = base_language(source_language)
    if base == "en":
        for segment in segments:
            segment.english_text = segment.source_text
        return

    translated = translate_texts([segment.source_text for segment in segments], "en")
    for segment, text in zip(segments, translated):
        segment.english_text = text


def left_column_header(left_language: str) -> str:
    normalized = left_language.strip().lower()
    if normalized == "es":
        return "Spanish Transcript"
    if normalized == "en":
        return "English Transcript"
    return "Source Transcript"


def render_text(
    metadata: VideoMetadata,
    segments: list[TranscriptSegment],
    source_kind: str,
    include_timestamps: bool,
    column_width: int,
    left_language: str,
) -> str:
    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    source_header = left_column_header(left_language)
    english_header = "English Translation"
    divider = f"{'-' * column_width}-+-{'-' * column_width}"
    lines = [
        f"Title: {metadata.title}",
        f"URL: {metadata.url}",
        f"Source language: {metadata.source_language or 'unknown'}",
        f"Transcript source: {source_kind}",
        f"Generated: {generated_at}",
        "",
        f"{source_header:<{column_width}} | {english_header:<{column_width}}",
        divider,
    ]

    for segment in segments:
        left_text = segment.display_text or segment.source_text
        if include_timestamps and segment.start_seconds is not None:
            left_text = f"[{compact_timestamp(segment.start_seconds)}] {left_text}"
        left_lines = textwrap.wrap(left_text, width=column_width) or [""]
        right_lines = textwrap.wrap(segment.english_text, width=column_width) or [""]
        row_count = max(len(left_lines), len(right_lines))
        for index in range(row_count):
            left = left_lines[index] if index < len(left_lines) else ""
            right = right_lines[index] if index < len(right_lines) else ""
            lines.append(f"{left:<{column_width}} | {right:<{column_width}}")
        lines.append(divider)

    return "\n".join(lines) + "\n"


def build_metadata(info: dict, language: str | None) -> VideoMetadata:
    return VideoMetadata(
        title=info.get("title") or "YouTube Video",
        url=info.get("webpage_url") or info.get("original_url") or "",
        duration_seconds=info.get("duration"),
        source_language=language or info.get("language"),
    )


def write_output(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def get_js_runtime_options() -> dict:
    node_path = shutil.which("node")
    if not node_path:
        return {}
    return {"js_runtimes": {"node": {"path": node_path}}}


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        info = extract_video_info(args.url)
        caption_track, caption_language, source_kind = select_caption_track(info)

        if caption_track:
            content = download_url_to_bytes(caption_track["url"])
            segments = parse_caption_bytes(content, caption_track.get("ext", "vtt"))
            for segment in segments:
                segment.source_kind = source_kind or "captions"
            source_language = caption_language or info.get("language")
        else:
            with tempfile.TemporaryDirectory(prefix="yt_transcript_") as temp_dir:
                audio_path = download_audio(args.url, Path(temp_dir))
                segments, detected_language = transcribe_audio(audio_path, args.model)
            source_kind = "asr"
            source_language = detected_language or info.get("language")

        segments = dedupe_and_merge_segments(segments)
        if not segments:
            raise RuntimeError("No transcript segments were produced.")

        populate_display_text(segments, source_language, args.left_language)
        translate_segments(segments, source_language)

        metadata = build_metadata(info, source_language)
        include_timestamps = args.timestamps == "on" or (
            args.timestamps == "auto" and any(seg.start_seconds is not None for seg in segments)
        )
        output = render_text(
            metadata=metadata,
            segments=segments,
            source_kind=source_kind or "unknown",
            include_timestamps=include_timestamps,
            column_width=max(20, args.column_width),
            left_language=args.left_language,
        )
        out_path = Path(args.out) if args.out else desktop_output_path(metadata.title)
        write_output(out_path, output)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(str(out_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
