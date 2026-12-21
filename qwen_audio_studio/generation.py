from __future__ import annotations

import json
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from qwen_audio_studio.api_client import ApiError, QwenApiClient, ServerAddress
from qwen_audio_studio.audio import validate_master_wav
from qwen_audio_studio.storage import ProjectStore, utc_now


class ConnectionCheck(QThread):
    result = Signal(bool, str, object)

    def __init__(self, host: str, port: int):
        super().__init__()
        self.host, self.port = host, port

    def run(self) -> None:
        try:
            client = QwenApiClient(ServerAddress(self.host, self.port), timeout=5)
            health = client.health()
            capabilities = client.capabilities() if health.get("status") == "ok" else {}
            if health.get("status") != "ok":
                raise ApiError("El servicio responde, pero el motor no está listo.")
            self.result.emit(True, f"Conectado · {health.get('model', 'Qwen3-TTS')}", capabilities)
        except Exception as exc:
            self.result.emit(False, str(exc), {})


class GenerationWorker(QThread):
    progress = Signal(object, int, int, str)
    completed = Signal(object, str)
    failed = Signal(object, str)

    def __init__(self, root: Path, project: dict, host: str, port: int):
        super().__init__()
        self.root = root
        self.project = deepcopy(project)
        self.host, self.port = host, port
        self._stop_after_current = threading.Event()

    def request_stop(self) -> None:
        self._stop_after_current.set()

    def _save(self, store: ProjectStore, processing: bool = True) -> None:
        store.save_project(self.project, processing=processing)

    def _emit_progress(self, store: ProjectStore, index: int, message: str, processing: bool = True) -> None:
        self._save(store, processing=processing)
        finished_count = sum(segment.get("status") == "completed" for segment in self.project["segments"])
        self.progress.emit(deepcopy(self.project), finished_count, len(self.project["segments"]), message)

    def _download_and_save(self, store: ProjectStore, client: QwenApiClient, index: int, job_id: str) -> None:
        segment = self.project["segments"][index]
        audio = client.audio(job_id)
        sample_rate, channels, duration = validate_master_wav(audio)
        path = Path(segment.get("audio_path") or store.fragment_path(self.project, index))
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".part")
        temporary.write_bytes(audio)
        temporary.replace(path)
        segment.update(
            {
                "status": "completed",
                "audio_path": str(path),
                "sample_rate": sample_rate,
                "channels": channels,
                "duration_seconds": duration,
                "completed_at": utc_now(),
                "error": None,
            }
        )
        self._emit_progress(store, index, f"Fragmento {index + 1} de {len(self.project['segments'])} completado")

    def _poll_job(self, store: ProjectStore, client: QwenApiClient, index: int, job_id: str) -> bool:
        segment = self.project["segments"][index]
        while True:
            state = client.job(job_id)
            segment["server_job_id"] = job_id
            segment["server_state"] = state["state"]
            if state["state"] == "completed":
                self._download_and_save(store, client, index, job_id)
                return True
            if state["state"] == "error":
                raise ApiError(state.get("message", "Falló la síntesis."))
            self._emit_progress(store, index, f"Generando fragmento {index + 1} de {len(self.project['segments'])}…")
            time.sleep(2)

    def run(self) -> None:
        store = ProjectStore(self.root)
        client = QwenApiClient(ServerAddress(self.host, self.port), timeout=20)
        segments = self.project.get("segments", [])
        if not segments:
            self.failed.emit(self.project, "Primero divide el texto en fragmentos.")
            return
        try:
            for index, segment in enumerate(segments):
                path = Path(segment.get("audio_path", "")) if segment.get("audio_path") else None
                if segment.get("status") == "completed" and path and path.exists():
                    continue
                if segment.get("status") == "completed":
                    segment["status"] = "pending"
                    segment["error"] = "No se encontró el WAV maestro; se volverá a generar tras confirmación."
                    self._save(store)
                    self.failed.emit(self.project, segment["error"])
                    return
                if segment.get("status") == "error":
                    self.failed.emit(self.project, segment.get("error") or "Hay un fragmento con error. Usa Reintentar.")
                    return
                if self._stop_after_current.is_set():
                    break

                self._emit_progress(store, index, f"Preparando fragmento {index + 1} de {len(segments)}…")
                job_id = segment.get("server_job_id")
                request_key = segment.get("idempotency_key")
                if segment.get("status") == "processing":
                    try:
                        if job_id:
                            status = client.job(job_id)
                        elif request_key:
                            status = client.request_by_key(request_key)
                            job_id = status["job_id"]
                        else:
                            raise ApiError("La tarea quedó en estado incierto. Revisa el servidor antes de reintentar.")
                    except ApiError as exc:
                        if exc.status == 404:
                            segment["status"] = "error"
                            segment["error"] = "El servidor ya no conserva la tarea. No se reenvió para evitar duplicar audio."
                            self._emit_progress(store, index, segment["error"], processing=False)
                            self.failed.emit(self.project, segment["error"])
                            return
                        raise
                else:
                    request_key = str(uuid.uuid4())
                    segment.update(
                        {
                            "status": "processing",
                            "idempotency_key": request_key,
                            "server_job_id": None,
                            "server_state": "submitting",
                            "error": None,
                            "started_at": utc_now(),
                        }
                    )
                    self._emit_progress(store, index, f"Enviando fragmento {index + 1} de {len(segments)}…")
                    status = client.create_job(
                        segment["text"],
                        self.project["voice_profile"],
                        request_key,
                        self.project.get("synthesis_parameters", {}).get("language", "Spanish"),
                    )
                    job_id = status["job_id"]
                    segment["server_job_id"] = job_id
                    segment["server_state"] = status["state"]
                    self._save(store)

                self._poll_job(store, client, index, job_id)
                if self._stop_after_current.is_set():
                    break

            self._save(store, processing=False)
            message = "Generación detenida después del fragmento actual." if self._stop_after_current.is_set() else "Cola procesada."
            self.completed.emit(self.project, message)
        except Exception as exc:
            if segments:
                active = next((s for s in segments if s.get("status") == "processing"), None)
                if active is not None:
                    active["status"] = "error"
                    active["error"] = str(exc)
                    active["failed_at"] = utc_now()
                    self._save(store, processing=False)
            self.failed.emit(self.project, str(exc))
