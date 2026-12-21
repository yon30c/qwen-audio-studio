# Qwen Audio Studio

Windows desktop client for producing long-form narration and audiobooks through a separate Qwen3-TTS API server.

The desktop app handles projects, text/document import, segmentation, voice profiles, generation progress, recovery of interrupted jobs, and WAV/MP3 export. Synthesis runs on the configured API server; the Windows app does not load the TTS model locally.

## Requirements

- Windows 10 or 11 (64-bit).
- Python 3.11, 3.12, or 3.13.
- A reachable Qwen Audio Studio API server.
- FFmpeg available on `PATH` for audio normalization, local transcription, and MP3 export.

Optional features:
- PDF import: install the `documents` extra.
- Local Spanish transcription: install the `transcription` extra. The Vosk Spanish model (~39 MB) is downloaded on first use and cached under the user's local application data.

## Install from source

Open PowerShell in the repository directory:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[documents,transcription]"
```

Start the application:

```powershell
python -m qwen_audio_studio
```

Or install only the core desktop dependencies with `python -m pip install -e .`.

## Full-text synthesis

The desktop client includes a separate **Full Synthesis** window for sending an entire text in one API job with a saved cloned-voice profile. This mode does not split the text or create chapter segments. If the API rejects the text length, the error is shown and the text is not automatically split or resubmitted. The resulting WAV is saved to the selected output folder.

Only cloned-voice profiles with an available reference WAV and its reference transcript can be selected.

## FFmpeg

Install an FFmpeg Windows build and make sure `ffmpeg.exe` is available on `PATH`. The app also checks the standard WinGet package location. Restart the terminal after changing PATH.

## Connect to the API

Start the Qwen Audio Studio API server separately. In the desktop app, enter the server's IP address/host and port, then use the connection check. The client currently uses HTTP; use it on a trusted LAN or behind an appropriately secured private network.

## Build a Windows executable

Install the build and runtime extras:

```powershell
python -m pip install -e ".[documents,transcription,build]"
```

Then build from the repository root:

```powershell
pyinstaller --noconfirm --clean --windowed --name "Qwen Audio Studio" --collect-all vosk --collect-all shiboken6 --collect-all PySide6 --hidden-import pypdf qwen_audio_studio/__main__.py
```

The distributable is created under `dist\Qwen Audio Studio\`. Test it on a clean Windows account before distributing it. FFmpeg is an external executable and is not bundled by this command.

## Project layout

```text
qwen_audio_studio/
  __init__.py
  __main__.py
  app.py
  api_client.py
  audio.py
  document_import.py
  generation.py
  segment_worker.py
  storage.py
  text_splitter.py
  transcription.py
  window.py
```

## Notes

- Project data and generated audio are stored locally, not committed to this repository.
- The local transcription feature uses Vosk; it is separate from server-side speech synthesis.
- The app validates the WAV format returned by the API before saving generated segments.
- This repository contains the desktop client, not the Qwen3-TTS model or API server.

## Development status

The source package and install/build metadata are being organized. Automated tests and a clean-machine executable build still need to be added and verified.
