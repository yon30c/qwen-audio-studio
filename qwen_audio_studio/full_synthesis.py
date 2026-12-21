from __future__ import annotations

import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from qwen_audio_studio.api_client import ApiError, QwenApiClient, ServerAddress
from qwen_audio_studio.audio import validate_master_wav


class FullSynthesisWorker(QThread):
    status = Signal(str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, host: str, port: int, text: str, profile: dict, output_dir: Path):
        super().__init__()
        self.host = host
        self.port = port
        self.text = text
        self.profile = dict(profile)
        self.output_dir = Path(output_dir)

    def run(self) -> None:
        try:
            client = QwenApiClient(ServerAddress(self.host, self.port), timeout=30)
            self.status.emit("Enviando el texto completo al servidor en una sola solicitud…")
            request_key = str(uuid.uuid4())
            job = client.create_job(self.text, self.profile, request_key, "Spanish")
            job_id = job["job_id"]

            started = time.monotonic()
            while True:
                state = client.job(job_id)
                if state.get("state") == "completed":
                    break
                if state.get("state") == "error":
                    raise ApiError(state.get("message") or "El servidor no pudo sintetizar el texto.")
                if time.monotonic() - started > 6 * 60 * 60:
                    raise TimeoutError("La síntesis superó el tiempo máximo de espera de seis horas.")
                self.status.emit("Generando audio… El servidor sigue procesando la solicitud completa.")
                time.sleep(2)

            self.status.emit("Descargando y validando el WAV…")
            audio = client.audio(job_id)
            validate_master_wav(audio)

            self.output_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            safe_name = re.sub(r"[^\w.-]+", "_", self.profile.get("name", "voz_clonada")).strip("._") or "voz_clonada"
            destination = self.output_dir / f"sintesis-completa-{safe_name}-{timestamp}.wav"
            temporary = destination.with_suffix(".wav.part")
            temporary.write_bytes(audio)
            temporary.replace(destination)
            self.completed.emit(str(destination))
        except Exception as exc:
            self.failed.emit(str(exc))


class FullSynthesisDialog(QDialog):
    def __init__(self, host: str, port: int, profiles: list[dict], output_dir: str | Path, parent=None):
        super().__init__(parent)
        self.host = host
        self.port = port
        self.profiles = [p for p in profiles if p.get("mode") == "voice_clone"]
        self.output_dir = Path(output_dir) / "FullSynthesis"
        self.worker: FullSynthesisWorker | None = None
        self.audio_path: Path | None = None

        self.setWindowTitle("Síntesis completa · Voz clonada")
        self.resize(820, 680)
        self.setMinimumSize(620, 480)

        intro = QLabel(
            "Envía todo el texto en una única solicitud usando un perfil de voz clonada. "
            "Esta ventana no crea capítulos ni fragmentos y nunca divide el texto automáticamente. "
            "Si el servidor rechaza la longitud, mostrará el error sin modificar el texto."
        )
        intro.setWordWrap(True)

        self.profile_combo = QComboBox()
        for profile in self.profiles:
            self.profile_combo.addItem(profile.get("name", "Voz clonada"), profile.get("id"))

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("Pega aquí el texto completo que quieres sintetizar…")
        self.text_edit.setMinimumHeight(300)

        self.output_edit = QLabel(str(self.output_dir))
        self.output_edit.setWordWrap(True)
        choose_output = QPushButton("Cambiar carpeta…")
        choose_output.clicked.connect(self._choose_output)

        output_row = QHBoxLayout()
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(choose_output)

        self.status_label = QLabel("Listo para sintetizar.")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()

        self.generate_button = QPushButton("Sintetizar texto completo")
        self.generate_button.setObjectName("primary")
        self.generate_button.clicked.connect(self._start)
        self.play_button = QPushButton("Abrir / reproducir WAV")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self._play_audio)
        self.close_button = QPushButton("Cerrar")
        self.close_button.clicked.connect(self.reject)

        actions = QHBoxLayout()
        actions.addWidget(self.generate_button)
        actions.addWidget(self.play_button)
        actions.addStretch(1)
        actions.addWidget(self.close_button)

        form = QFormLayout()
        form.addRow("Perfil clonado", self.profile_combo)
        form.addRow("Carpeta de salida", output_row)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(QLabel("Texto completo"))
        layout.addWidget(self.text_edit, 1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)
        layout.addLayout(actions)

        if not self.profiles:
            self.profile_combo.addItem("No hay perfiles clonados", None)
            self.generate_button.setEnabled(False)
            self.status_label.setText("Crea primero un perfil mediante «Clonar voz…» en Ajustes.")

    def _choose_output(self):
        selected = QFileDialog.getExistingDirectory(self, "Elegir carpeta para el WAV", str(self.output_dir))
        if selected:
            self.output_dir = Path(selected)
            self.output_edit.setText(str(self.output_dir))

    def _start(self):
        text = self.text_edit.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "Texto vacío", "Pega o escribe el texto que quieres sintetizar.")
            return
        profile_id = self.profile_combo.currentData()
        profile = next((p for p in self.profiles if p.get("id") == profile_id), None)
        if profile is None:
            QMessageBox.information(self, "Voz clonada requerida", "Selecciona un perfil de voz clonada.")
            return
        reference = Path(profile.get("reference_audio_path", ""))
        if not reference.is_file():
            QMessageBox.warning(self, "Muestra no disponible", "No se encuentra el audio de referencia de este perfil clonado.")
            return
        if not profile.get("reference_text", "").strip():
            QMessageBox.warning(self, "Transcripción requerida", "El perfil clonado no tiene el texto de referencia de su muestra.")
            return

        self.generate_button.setEnabled(False)
        self.play_button.setEnabled(False)
        self.close_button.setEnabled(False)
        self.progress.show()
        self.status_label.setText("Preparando la solicitud…")
        self.worker = FullSynthesisWorker(self.host, self.port, text, profile, self.output_dir)
        self.worker.status.connect(self.status_label.setText)
        self.worker.completed.connect(self._on_completed)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

    def _on_completed(self, path: str):
        self.audio_path = Path(path)
        self.status_label.setText(f"Síntesis completa terminada. WAV guardado en: {path}")
        self.play_button.setEnabled(True)

    def _on_failed(self, message: str):
        self.status_label.setText("La síntesis no pudo completarse.")
        QMessageBox.warning(
            self,
            "Error de síntesis",
            f"{message}\n\nEl texto no se dividió ni se volvió a enviar automáticamente.",
        )

    def _on_finished(self):
        self.progress.hide()
        self.generate_button.setEnabled(bool(self.profiles))
        self.close_button.setEnabled(True)
        self.worker = None

    def _play_audio(self):
        if self.audio_path and self.audio_path.is_file():
            try:
                os.startfile(str(self.audio_path))
            except OSError as exc:
                QMessageBox.warning(self, "No se pudo abrir el audio", str(exc))

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "Síntesis en curso", "Espera a que termine la solicitud antes de cerrar esta ventana.")
            event.ignore()
            return
        event.accept()
