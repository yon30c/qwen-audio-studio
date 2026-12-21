from __future__ import annotations

import json
import base64
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from qwen_audio_studio.audio import validate_master_wav


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ServerAddress:
    host: str
    port: int

    @property
    def base_url(self) -> str:
        host = self.host.strip().removeprefix("http://").removeprefix("https://").strip("/")
        if "://" in host or not host:
            raise ApiError("Escribe solo la IP o el nombre del servidor.")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.port}"


class QwenApiClient:
    def __init__(self, address: ServerAddress, timeout: float = 15.0):
        self.base_url = address.base_url
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, path: str, data: dict | None = None, headers: dict | None = None, timeout: float | None = None):
        request_headers = {"Accept": "application/json", **(headers or {})}
        body = None
        method = "GET"
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json; charset=utf-8"
            method = "POST"
        request = urllib.request.Request(self.base_url + path, data=body, headers=request_headers, method=method)
        try:
            return self.opener.open(request, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                payload = json.loads(exc.read().decode("utf-8"))
                detail = str(payload.get("detail", ""))
            except Exception:
                pass
            messages = {
                404: "El servidor no conserva esa tarea.",
                409: detail or "El servidor está ocupado.",
                422: detail or "La solicitud no cumple el formato esperado.",
                503: detail or "El motor de síntesis no está disponible.",
            }
            raise ApiError(messages.get(exc.code, detail or f"El servidor respondió con error {exc.code}."), exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(f"No se pudo completar la conexión con el servidor: {exc}") from exc

    def _json(self, path: str, data: dict | None = None, headers: dict | None = None, timeout: float | None = None):
        with self._request(path, data, headers, timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def health(self) -> dict:
        return self._json("/health")

    def capabilities(self) -> dict:
        return self._json("/v1/capabilities")

    def count_tokens(self, texts: list[str], voice_profile: dict, language: str = "Spanish") -> list[int]:
        counts: list[int] = []
        mode = voice_profile.get("mode", "voice_design")
        conditioning = (
            {
                "voice_mode": "voice_clone",
                "reference_text": voice_profile.get("reference_text", ""),
                "reference_duration_seconds": voice_profile.get("reference_duration_seconds", 0),
            }
            if mode == "voice_clone"
            else {"voice_mode": "voice_design", "voice_description": voice_profile.get("description", "")}
        )
        for start in range(0, len(texts), 128):
            batch = texts[start : start + 128]
            result = self._json(
                "/v1/token-count/batch",
                {"texts": batch, **conditioning, "language": language},
                timeout=max(self.timeout, 30.0),
            )
            counts.extend(result["counts"])
        return counts

    def request_by_key(self, idempotency_key: str) -> dict:
        return self._json("/v1/requests/" + urllib.parse.quote(idempotency_key, safe=""))

    def create_job(self, text: str, voice_profile: dict, key: str, language: str = "Spanish") -> dict:
        mode = voice_profile.get("mode", "voice_design")
        payload = {"text": text, "language": language, "voice_mode": mode}
        if mode == "voice_clone":
            reference_path = Path(voice_profile.get("reference_audio_path", ""))
            audio = reference_path.read_bytes()
            _, _, duration = validate_master_wav(audio)
            payload.update(
                {
                    "reference_audio_base64": base64.b64encode(audio).decode("ascii"),
                    "reference_text": voice_profile.get("reference_text", ""),
                    "reference_duration_seconds": duration,
                }
            )
        else:
            payload["voice_description"] = voice_profile.get("description", "")
        return self._json(
            "/v1/jobs",
            payload,
            {"Idempotency-Key": key},
            timeout=30.0,
        )

    def job(self, job_id: str) -> dict:
        return self._json("/v1/jobs/" + urllib.parse.quote(job_id, safe=""))

    def audio(self, job_id: str) -> bytes:
        with self._request("/v1/jobs/" + urllib.parse.quote(job_id, safe="") + "/audio", timeout=120.0) as response:
            return response.read()
