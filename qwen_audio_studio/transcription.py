from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import wave
import zipfile
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from qwen_audio_studio.audio import _find_ffmpeg


MODEL_NAME = "vosk-model-small-es-0.42"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"


def _model_cache_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "QwenAudioStudio" / "models" / MODEL_NAME


def _ensure_model(status_callback) -> Path:
    model_path = _model_cache_path()
    if (model_path / "am").is_dir() and (model_path / "conf").is_dir():
        return model_path

    model_path.parent.mkdir(parents=True, exist_ok=True)
    status_callback("Descargando el modelo local de español (unos 39 MB; solo la primera vez)…")
    with tempfile.TemporaryDirectory(prefix="qas-vosk-", dir=model_path.parent) as temporary_dir:
        temporary_path = Path(temporary_dir)
        archive_path = temporary_path / "model.zip"
        request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "QwenAudioStudio/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response, archive_path.open("wb") as archive_file:
            total = int(response.headers.get("Content-Length", "0") or 0)
            downloaded = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                archive_file.write(chunk)
                downloaded += len(chunk)
                if total:
                    status_callback(f"Descargando modelo local… {min(100, downloaded * 100 // total)}%")

        status_callback("Preparando el modelo local…")
        extracted = temporary_path / "extracted"
        extracted.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                target = (extracted / member.filename).resolve()
                if extracted.resolve() not in target.parents and target != extracted.resolve():
                    raise ValueError("El archivo del modelo contiene una ruta no válida.")
            archive.extractall(extracted)
        model_source = extracted / MODEL_NAME
        if not (model_source / "am").is_dir():
            candidates = [path for path in extracted.iterdir() if path.is_dir() and (path / "am").is_dir()]
            if not candidates:
                raise ValueError("El modelo de transcripción descargado está incompleto.")
            model_source = candidates[0]
        staging_path = model_path.with_name(model_path.name + ".installing")
        if staging_path.exists():
            shutil.rmtree(staging_path)
        shutil.move(str(model_source), str(staging_path))
        if model_path.exists():
            shutil.rmtree(model_path)
        staging_path.replace(model_path)
    return model_path


def _prepare_wav(source: Path, output_path: Path) -> None:
    executable = _find_ffmpeg()
    if not executable:
        raise RuntimeError("No se encontró FFmpeg para preparar el audio en Windows.")
    result = subprocess.run(
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(output_path),
        ],
        capture_output=True,
        timeout=90,
        check=False,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(message or "No se pudo preparar la muestra de audio.")


def transcribe_local(source: Path, status_callback) -> str:
    if not source.is_file():
        raise ValueError("Selecciona o graba una muestra de audio antes de transcribirla.")
    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel
    except ImportError as exc:
        raise RuntimeError("El transcriptor local no está instalado en esta versión de la app.") from exc
    executable = _find_ffmpeg()
    if not executable:
        raise RuntimeError("No se encontró FFmpeg para preparar el audio en Windows.")
    model_path = _ensure_model(status_callback)

    status_callback("Transcribiendo en este equipo…")
    SetLogLevel(-1)
    model = Model(str(model_path))
    with tempfile.NamedTemporaryFile(prefix="qas-transcription-", suffix=".wav", delete=False) as temporary:
        wav_path = Path(temporary.name)
    try:
        _prepare_wav(source, wav_path)
        with wave.open(str(wav_path), "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000:
                raise ValueError("No se pudo convertir la muestra a PCM mono de 16 kHz.")
            recognizer = KaldiRecognizer(model, 16000)
            pieces = []
            while True:
                chunk = audio.readframes(8000)
                if not chunk:
                    break
                if recognizer.AcceptWaveform(chunk):
                    text = json.loads(recognizer.Result()).get("text", "").strip()
                    if text:
                        pieces.append(text)
            final_text = json.loads(recognizer.FinalResult()).get("text", "").strip()
            if final_text:
                pieces.append(final_text)
        result = " ".join(pieces).strip()
        if not result:
            raise ValueError("No se detectó voz clara en la muestra. Prueba con menos ruido y vuelve a intentarlo.")
        return result
    finally:
        wav_path.unlink(missing_ok=True)


class TranscriptionWorker(QThread):
    status = Signal(str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, source: Path, parent=None):
        super().__init__(parent)
        self.source = source

    def run(self):
        try:
            text = transcribe_local(self.source, self.status.emit)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.completed.emit(text)
