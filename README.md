# TubeScribe

A small portable Windows app that downloads transcripts (subtitles) of every video in a YouTube playlist into a folder on your computer. Each transcript is saved as a `.txt` file named after the video.

![TubeScribe window](docs/screenshot.png)

## Download and run

1. Go to [Releases](../../releases/latest) and download `TubeScribe.exe`.
2. Put it in any folder and double-click it. No installation, no admin rights and no Python needed.

### "Windows protected your PC" on first launch

The first time you run it, Windows may show a blue **Windows protected your PC** (SmartScreen) warning. This is normal for small free apps: the `.exe` is not digitally signed, because a code-signing certificate costs a few hundred euros a year. It does not mean the app is harmful.

To run it anyway:

1. Click **More info**.
2. Click **Run anyway**.

Windows remembers this choice, so the warning appears only once. If you prefer not to run an unsigned `.exe`, you can run TubeScribe from the source code instead (see below).

## Features

- Works on a whole playlist or on a single video.
- Uses the video's original language by default. After **Load** you can pick another available language: manual subtitles or transcripts of AI-dubbed audio tracks.
- Skips videos that were already downloaded. It recognises them by video ID, so renamed files are still skipped.
- Optional timestamps on every line.
- Readable error messages for bad links, private or unavailable videos, missing folders and lost connection.
- Interface in 8 languages: Czech, English, Spanish, German, French, Chinese, Japanese and Hindi.
- Portable: a single `.exe` that needs no installation and no admin rights. Settings are kept in `TubeScribe_config.json` next to the `.exe`.

> YouTube blocks downloads of its machine-translated subtitles (HTTP 429), so TubeScribe offers only languages that can actually be downloaded.

## Run from source (Python)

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

## License

[MIT](LICENSE) © 2026 Pavla Novotná (Allegorise)

Not affiliated with YouTube or Google.
