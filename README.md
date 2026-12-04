# TubeScribe

A small portable Windows app that downloads transcripts (subtitles) of every video in a YouTube playlist into a folder on your computer. Each transcript is saved as a `.txt` file named after the video.

## Features

- Works on a whole playlist or on a single video.
- Uses the video's original language by default. After **Load** you can pick another available language: manual subtitles or transcripts of AI-dubbed audio tracks.
- Skips videos that were already downloaded. It recognises them by video ID, so renamed files are still skipped.
- Optional timestamps on every line.
- Readable error messages for bad links, private or unavailable videos, missing folders and lost connection.
- Interface in 8 languages: Czech, English, Spanish, German, French, Chinese, Japanese and Hindi.
- Portable: a single `.exe` that needs no installation and no admin rights. Settings are kept in `TubeScribe_config.json` next to the `.exe`.

> YouTube blocks downloads of its machine-translated subtitles (HTTP 429), so TubeScribe offers only languages that can actually be downloaded.

## Run from source

```bash
pip install -r requirements.txt
python prepisy_app.py
```

## Build the portable .exe

```bash
pyinstaller --noconfirm --onefile --windowed --name TubeScribe --icon ikona.ico --add-data "ikona.ico;." --collect-data customtkinter prepisy_app.py
```

The result is `dist/TubeScribe.exe`.

## Files

| File | Purpose |
|---|---|
| `prepisy_app.py` | The app: download logic and window |
| `preklady.py` | Interface texts in all languages |
| `vytvor_ikonu.py` | Draws the icon (`ikona.ico`, `ikona.png`) |

Not affiliated with YouTube or Google.
