from __future__ import annotations

import shutil
import struct
import subprocess
import os
import tempfile
from pathlib import Path


def _wav_chunks(data: bytes) -> tuple[bytes, bytes, tuple[int, int, int, int]]:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("El servidor no devolvió un WAV válido.")
    if struct.unpack_from("<I", data, 4)[0] != len(data) - 8:
        raise ValueError("El tamaño del WAV recibido no coincide.")
    offset = 12
    fmt_chunk = None
    audio_chunk = None
    fmt_values = None
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", data, offset + 4)[0]
        chunk_start = offset + 8
        chunk_end = chunk_start + chunk_size
        if chunk_end > len(data):
            raise ValueError("El WAV está incompleto.")
        chunk_data = data[chunk_start:chunk_end]
        if chunk_id == b"fmt ":
            fmt_chunk = chunk_data
            if len(chunk_data) < 16:
                raise ValueError("El encabezado del WAV está incompleto.")
            audio_format, channels, sample_rate, _, _, bits = struct.unpack_from("<HHIIHH", chunk_data)
            fmt_values = (audio_format, channels, sample_rate, bits)
        elif chunk_id == b"data":
            audio_chunk = chunk_data
        offset = chunk_end + (chunk_size & 1)
    if fmt_chunk is None or audio_chunk is None or fmt_values is None:
        raise ValueError("El WAV no contiene audio reconocible.")
    return fmt_chunk, audio_chunk, fmt_values


def validate_master_wav(data: bytes) -> tuple[int, int, float]:
    _, audio, (audio_format, channels, sample_rate, bits) = _wav_chunks(data)
    if (audio_format, channels, sample_rate, bits) != (3, 1, 24000, 32):
        raise ValueError(
            f"Formato de WAV inesperado ({audio_format}, {channels} canales, {sample_rate} Hz, {bits} bit)."
        )
    return sample_rate, channels, len(audio) / (channels * sample_rate * (bits / 8))


def _find_ffmpeg() -> str | None:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        for package in packages.glob("Gyan.FFmpeg_*"):
            executable = next((str(candidate) for candidate in package.rglob("ffmpeg.exe")), None)
            if executable:
                return executable
    return None


def normalize_reference_audio(source: Path) -> tuple[bytes, float]:
    executable = _find_ffmpeg()
    if not executable:
        raise RuntimeError("No se encontró ffmpeg para preparar la muestra de voz.")
    if not source.is_file() or source.stat().st_size > 100_000_000:
        raise ValueError("Selecciona un archivo de audio válido de menos de 100 MB.")
    with tempfile.NamedTemporaryFile(prefix="qas-normalized-", suffix=".wav", delete=False) as temporary:
        output_path = Path(temporary.name)
    try:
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
                "-t",
                "31",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "24000",
                "-c:a",
                "pcm_f32le",
                "-f",
                "wav",
                str(output_path),
            ],
            capture_output=True,
            timeout=90,
            check=False,
        )
        if result.returncode != 0:
            raise ValueError(
                result.stderr.decode("utf-8", errors="replace").strip()
                or "No se pudo leer el audio de referencia."
            )
        audio = output_path.read_bytes()
        _, _, duration = validate_master_wav(audio)
        if duration < 1.0 or duration > 30.0:
            raise ValueError(
                "La muestra debe durar entre 1 y 30 segundos. Para mejores resultados, usa una voz clara y sin música."
            )
        return audio, duration
    finally:
        output_path.unlink(missing_ok=True)


def join_wav_files(paths: list[Path], destination: Path) -> float:
    if not paths:
        raise ValueError("No hay fragmentos WAV para unir.")
    fmt_chunk: bytes | None = None
    format_values = None
    data_chunks: list[bytes] = []
    for path in paths:
        current_fmt, audio, current_values = _wav_chunks(path.read_bytes())
        if fmt_chunk is None:
            fmt_chunk, format_values = current_fmt, current_values
        elif current_fmt != fmt_chunk or current_values != format_values:
            raise ValueError("Los fragmentos tienen formatos distintos y no se pueden unir sin conversión.")
        data_chunks.append(audio)
    assert fmt_chunk is not None and format_values is not None
    audio_data = b"".join(data_chunks)
    fmt_pad = b"\0" if len(fmt_chunk) & 1 else b""
    audio_pad = b"\0" if len(audio_data) & 1 else b""
    fmt_section = b"fmt " + struct.pack("<I", len(fmt_chunk)) + fmt_chunk + fmt_pad
    audio_section = b"data" + struct.pack("<I", len(audio_data)) + audio_data + audio_pad
    riff_size = 4 + len(fmt_section) + len(audio_section)
    output = b"RIFF" + struct.pack("<I", riff_size) + b"WAVE" + fmt_section + audio_section
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.write_bytes(output)
    temporary.replace(destination)
    sample_rate = format_values[2]
    return len(audio_data) / (format_values[1] * sample_rate * (format_values[3] / 8))


def export_mp3(wav_path: Path, mp3_path: Path, bitrate_kbps: int = 192) -> None:
    executable = _find_ffmpeg()
    if not executable:
        raise RuntimeError("No se encontró ffmpeg en Windows. WAV maestro conservado sin cambios.")
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = mp3_path.with_name(mp3_path.stem + ".exporting.mp3")
    result = subprocess.run(
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(wav_path),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            f"{bitrate_kbps}k",
            str(temporary),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    if result.returncode != 0:
        if temporary.exists():
            temporary.unlink()
        raise RuntimeError(result.stderr.strip() or "ffmpeg no pudo exportar el MP3.")
    temporary.replace(mp3_path)
