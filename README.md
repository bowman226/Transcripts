# Transcripts

Tools for generating bilingual YouTube transcripts.

## Files

- `youtube_bilingual_transcript.py`: main transcript generator
- `repair_spanish_english_transcript.py`: repairs an existing bilingual file by replacing the left column with a subtitle track
- `transcript.cmd`: Windows wrapper command that defaults the left column to Spanish

## Requirements

- Python 3.10+
- FFmpeg available on `PATH` for audio fallback

Install Python dependencies:

```powershell
pip install -r requirements.txt
```

## Usage

Run the Python script directly:

```powershell
python .\youtube_bilingual_transcript.py --url "https://www.youtube.com/watch?v=QBvu74vJGuo" --left-language es
```

Use the Windows wrapper:

```powershell
.\transcript.cmd "https://www.youtube.com/watch?v=QBvu74vJGuo"
```

Show wrapper help:

```powershell
.\transcript.cmd help
```

## Notes

- The main script prefers YouTube captions and falls back to Whisper transcription if captions are missing.
- `--out` is optional. If omitted, output is written to the Desktop using the video title.
- `repair_spanish_english_transcript.py` is useful when you already have an English column and want to replace only the source column.
