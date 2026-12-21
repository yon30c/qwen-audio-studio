from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


LEGACY_ROOT = Path("F:/Editorial/Audio")
APP_DATA_ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Qwen Audio Studio"
LOCAL_AUDIO_OUTPUT = Path(os.environ.get("USERPROFILE", Path.home())) / "Documents" / "Qwen Audio Studio" / "Masters"
DEFAULT_ROOT = APP_DATA_ROOT
DEFAULT_AUDIO_OUTPUT = LEGACY_ROOT / "Masters" if LEGACY_ROOT.exists() else LOCAL_AUDIO_OUTPUT
DEFAULT_VOICE_NAME = "Narrador latinoamericano neutro"
DEFAULT_VOICE_DESCRIPTION = (
    "Voz de narrador profesional de audiolibros en español latinoamericano neutro. "
    "Voz adulta, cálida, natural y expresiva, con timbre agradable, ligeramente profundo y resonante. "
    "Dicción clara y precisa, pronunciación latinoamericana internacional, sin acento regional marcado. "
    "Ritmo conversacional moderado, con pausas naturales y entonación fluida. "
    "Transmite cercanía, inteligencia, serenidad y confianza. "
    "Tiene capacidad para narrar tanto textos educativos como historias literarias, utilizando énfasis sutiles y cambios naturales de entonación. "
    "Evita la voz robótica, la monotonía, la exageración teatral y la entonación de locución publicitaria. "
    "La interpretación debe sentirse humana, envolvente y profesional."
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_slug(value: str) -> str:
    slug = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE).strip(" ._-")
    return (slug[:72] or "Sin_titulo")


def profile_snapshot(profile: dict[str, Any]) -> dict[str, Any]:
    snapshot = {"id": profile["id"], "name": profile["name"], "mode": profile.get("mode", "voice_design")}
    if snapshot["mode"] == "voice_clone":
        snapshot.update(
            {
                "reference_audio_path": profile.get("reference_audio_path"),
                "reference_text": profile.get("reference_text", ""),
                "reference_duration_seconds": profile.get("reference_duration_seconds", 0),
                "reference_audio_sha256": profile.get("reference_audio_sha256", ""),
            }
        )
    else:
        snapshot["description"] = profile.get("description", "")
    return snapshot


def atomic_json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=".writing-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


class ProjectStore:
    def __init__(self, root: Path = DEFAULT_ROOT):
        self.root = Path(root)
        if self.root == APP_DATA_ROOT:
            self._migrate_legacy_data()
        for relative in (
            "Config/VoiceProfiles",
            "Projects",
            "Production/Queue",
            "Production/Processing",
            "Production/Failed",
            "Masters/WAV",
            "Masters/MP3",
            "Temp",
            "Logs",
        ):
            (self.root / relative).mkdir(parents=True, exist_ok=True)
        self.settings_path = self.root / "Config" / "settings.json"
        self._ensure_default_profile()

    def _migrate_legacy_data(self) -> None:
        marker = self.root / ".legacy-data-migrated"
        if marker.exists() or not LEGACY_ROOT.is_dir():
            return
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            for name in ("Config", "Projects", "Production"):
                source = LEGACY_ROOT / name
                if not source.is_dir():
                    continue
                for path in source.rglob("*"):
                    if path.is_dir():
                        continue
                    destination = self.root / path.relative_to(LEGACY_ROOT)
                    if not destination.exists():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, destination)
        except OSError:
            return
        for folder in (self.root / "Config", self.root / "Projects", self.root / "Production"):
            if not folder.exists():
                continue
            for path in folder.rglob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    self._rewrite_legacy_references(data)
                    atomic_json_write(path, data)
                except (OSError, json.JSONDecodeError, TypeError):
                    continue
        try:
            marker.write_text("Migrated from F:/Editorial/Audio\n", encoding="utf-8")
        except OSError:
            pass

    def _rewrite_legacy_references(self, value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for child_key, child in value.items():
                if child_key in {"reference_audio_path", "project_path"} and isinstance(child, str):
                    value[child_key] = self._localize_legacy_path(child)
                else:
                    self._rewrite_legacy_references(child, child_key)
        elif isinstance(value, list):
            for child in value:
                self._rewrite_legacy_references(child, key)

    def _localize_legacy_path(self, value: str) -> str:
        normalized = value.replace("\\", "/")
        prefix = "F:/Editorial/Audio"
        if normalized.casefold().startswith(prefix.casefold() + "/") or normalized.casefold() == prefix.casefold():
            suffix = normalized[len(prefix):].lstrip("/")
            return str(self.root / Path(suffix)) if suffix else str(self.root)
        return value

    @staticmethod
    def _path_uses_offline_drive(value: str | Path) -> bool:
        if os.name != "nt":
            return False
        drive = Path(value).drive
        return bool(drive) and not Path(f"{drive}\\").exists()

    def _ensure_default_profile(self) -> None:
        profiles = list(self.profile_paths())
        if profiles:
            return
        profile = {
            "id": str(uuid.uuid4()),
            "name": DEFAULT_VOICE_NAME,
            "description": DEFAULT_VOICE_DESCRIPTION,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        self.save_profile(profile)

    def profile_paths(self):
        return sorted((self.root / "Config" / "VoiceProfiles").glob("*.json"))

    def load_profiles(self) -> list[dict[str, Any]]:
        profiles = []
        for path in self.profile_paths():
            try:
                profile = json.loads(path.read_text(encoding="utf-8"))
                profiles.append(profile)
            except (OSError, json.JSONDecodeError):
                continue
        return sorted(profiles, key=lambda item: item.get("name", "").casefold())

    def save_profile(self, profile: dict[str, Any]) -> None:
        profile = dict(profile)
        profile["updated_at"] = utc_now()
        path = self.root / "Config" / "VoiceProfiles" / f"{profile['id']}.json"
        atomic_json_write(path, profile)

    def delete_profile(self, profile_id: str) -> None:
        path = self.root / "Config" / "VoiceProfiles" / f"{profile_id}.json"
        if path.exists():
            path.unlink()

    def load_settings(self) -> dict[str, Any]:
        defaults = {
            "server_host": "10.0.0.81",
            "server_port": 8766,
            "fragment_target_tokens": 1500,
            "audio_output_dir": str(DEFAULT_AUDIO_OUTPUT),
        }
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            settings = {**defaults, **saved}
            if self._path_uses_offline_drive(settings.get("audio_output_dir", "")):
                settings["audio_output_dir"] = str(LOCAL_AUDIO_OUTPUT)
            return settings
        except (OSError, json.JSONDecodeError):
            return defaults

    def save_settings(self, settings: dict[str, Any]) -> None:
        atomic_json_write(self.settings_path, settings)

    def new_project(
        self,
        work_name: str,
        chapter_name: str,
        original_text: str,
        voice: dict[str, Any],
        audio_output_dir: str | None = None,
    ) -> dict[str, Any]:
        project_id = str(uuid.uuid4())
        project_dir = self.root / "Projects" / safe_slug(work_name) / f"{safe_slug(chapter_name)}_{project_id[:8]}"
        project_dir.mkdir(parents=True, exist_ok=True)
        return {
            "project_id": project_id,
            "project_name": f"{work_name} — {chapter_name}",
            "work_name": work_name,
            "chapter_name": chapter_name,
            "project_path": str(project_dir / "project.json"),
            "audio_output_dir": str(Path(audio_output_dir or DEFAULT_AUDIO_OUTPUT)),
            "original_text": original_text,
            "voice_profile": profile_snapshot(voice),
            "synthesis_parameters": {"language": "Spanish", "audio_format": "WAV", "audio_subtype": "FLOAT"},
            "created_at": utc_now(),
            "updated_at": utc_now(),
            "segments": [],
            "chapter_wav": None,
            "chapter_mp3": None,
        }

    def save_project(self, project: dict[str, Any], processing: bool = False) -> None:
        project["updated_at"] = utc_now()
        canonical = Path(project["project_path"])
        atomic_json_write(canonical, project)
        project_id = project["project_id"]
        pending = any(s.get("status") != "completed" for s in project.get("segments", []))
        failed = any(s.get("status") == "error" for s in project.get("segments", []))
        manifests = {
            self.root / "Production/Queue" / f"{project_id}.json",
            self.root / "Production/Processing" / f"{project_id}.json",
            self.root / "Production/Failed" / f"{project_id}.json",
        }
        target = None
        if failed:
            target = self.root / "Production/Failed" / f"{project_id}.json"
        elif pending and processing:
            target = self.root / "Production/Processing" / f"{project_id}.json"
        elif pending:
            target = self.root / "Production/Queue" / f"{project_id}.json"
        if target:
            atomic_json_write(target, {"project_id": project_id, "project_path": str(canonical), "updated_at": project["updated_at"]})
        for manifest in manifests:
            if manifest != target and manifest.exists():
                manifest.unlink()

    def find_projects(self) -> list[Path]:
        files = list((self.root / "Projects").glob("**/project.json"))
        return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)

    def load_project(self, path: Path) -> dict[str, Any]:
        project = json.loads(path.read_text(encoding="utf-8"))
        project["project_path"] = str(path)
        if self._path_uses_offline_drive(project.get("audio_output_dir", "")):
            project["audio_output_dir"] = str(LOCAL_AUDIO_OUTPUT)
        return project

    def fragment_path(self, project: dict[str, Any], index: int) -> Path:
        folder = Path(project.get("audio_output_dir") or (self.root / "Masters")) / "WAV" / safe_slug(project["work_name"]) / safe_slug(project["chapter_name"]) / project["project_id"]
        segment_id = project["segments"][index].get("id", f"{index + 1:03d}")
        return folder / f"fragment-{index + 1:03d}-{segment_id[:8]}.wav"

    def chapter_wav_path(self, project: dict[str, Any]) -> Path:
        return (
            Path(project.get("audio_output_dir") or (self.root / "Masters"))
            / "WAV"
            / safe_slug(project["work_name"])
            / safe_slug(project["chapter_name"])
            / project["project_id"]
            / "chapter.wav"
        )

    def chapter_mp3_path(self, project: dict[str, Any]) -> Path:
        return (
            Path(project.get("audio_output_dir") or (self.root / "Masters"))
            / "MP3"
            / safe_slug(project["work_name"])
            / safe_slug(project["chapter_name"])
            / f"{project['project_id']}.mp3"
        )


def copy_queue_manifest_to_processing(store: ProjectStore, project: dict[str, Any]) -> None:
    store.save_project(project, processing=True)
