from __future__ import annotations

import json
import hashlib
import os
import ctypes
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qwen_audio_studio.api_client import ApiError, QwenApiClient, ServerAddress
from qwen_audio_studio.audio import export_mp3, join_wav_files, normalize_reference_audio
from qwen_audio_studio.document_import import extract_document_text
from qwen_audio_studio.generation import ConnectionCheck, GenerationWorker
from qwen_audio_studio.full_synthesis import FullSynthesisDialog
from qwen_audio_studio.segment_worker import SegmentWorker
from qwen_audio_studio.storage import DEFAULT_AUDIO_OUTPUT, DEFAULT_ROOT, ProjectStore, profile_snapshot, utc_now
from qwen_audio_studio.transcription import TranscriptionWorker


VOICE_DESIGN_PRESETS = {
    "audiobook": {
        "name": "Narrador latino neutro",
        "en": "A native Latin American Spanish male speaker in his late 30s with a neutral, pan-Hispanic accent. Warm, resonant baritone timbre, moderate and steady pace with natural pauses at punctuation, delivering a calm, intimate, and engaging tone for long-form audiobook narration.",
        "es": "Locutor nativo de español latinoamericano neutro de unos 38 años. Timbre barítono cálido y resonante, ritmo moderado y constante con pausas naturales, tono tranquilo, cercano y envolvente ideal para audiolibros.",
    },
    "analyst": {
        "name": "Analista de resúmenes",
        "en": "A native Latin American Spanish male speaker in his early 40s with a clean, neutral accent and authoritative mid-low voice. Slightly brisk, articulate delivery with clear emphasis on key concepts, confident and analytical tone suitable for non-fiction book summaries.",
        "es": "Locutor nativo de español latinoamericano de unos 40 años con acento neutro limpio y voz medio-grave con autoridad. Dicción articulada, ritmo ligeramente ágil enfatizando ideas clave, tono seguro y analítico para resúmenes de libros.",
    },
    "warm_female": {
        "name": "Narradora cálida",
        "en": "A native Latin American Spanish female speaker in her mid-30s with a soft, neutral accent and warm mid-range pitch. Smooth vocal texture, unhurried pace with subtle, natural emotional inflection, soothing and empathetic tone for audiobooks and book summaries.",
        "es": "Locutora nativa de español latinoamericano neutro de unos 35 años, tono medio cálido y textura suave. Ritmo pausado con inflexiones naturales y sutiles, empática y relajante, ideal para audiolibros y resúmenes.",
    },
    "deep_story": {
        "name": "Narrador profundo",
        "en": "A deep, magnetic native Latin American Spanish male voice in his late 40s with a neutral accent and rich baritone resonance. Deliberate, measured pacing that gives weight to key phrases, serious and captivating tone suitable for historical and dramatic audiobooks.",
        "es": "Voz masculina profunda y magnética de español latinoamericano neutro, cerca de los 50 años, timbre barítono con gran resonancia. Ritmo pausado y deliberado que da peso a cada frase, tono serio y cautivador para historia y narrativa dramática.",
    },
}


class ProfileDialog(QDialog):
    def __init__(self, name: str = "", description: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Perfil de voz")
        self.resize(680, 560)
        self.name_edit = QLineEdit(name)
        self.description_edit = QPlainTextEdit(description)
        self.preset_combo = QComboBox()
        for key, preset in VOICE_DESIGN_PRESETS.items():
            self.preset_combo.addItem(preset["name"], key)
        self.preset_language_combo = QComboBox()
        self.preset_language_combo.addItem("Español", "es")
        self.preset_language_combo.addItem("English", "en")
        self.accent_combo = QComboBox()
        self.accent_combo.addItem("Latino neutro (pan-hispánico)", "neutral")
        self.accent_combo.addItem("Mexicano neutro", "mexican")
        self.accent_combo.addItem("Colombiano neutro", "colombian")
        apply_preset_button = QPushButton("Cargar ejemplo")
        apply_preset_button.clicked.connect(self._apply_preset)
        form = QFormLayout()
        form.addRow("Nombre", self.name_edit)
        preset_row = QHBoxLayout()
        preset_row.addWidget(self.preset_combo, 2)
        preset_row.addWidget(self.preset_language_combo, 1)
        preset_row.addWidget(self.accent_combo, 1)
        preset_row.addWidget(apply_preset_button)
        form.addRow("Ejemplos de voz", preset_row)
        form.addRow("Descripción para VoiceDesign", self.description_edit)
        tips = QLabel(
            "Para comparar el acento, conserva el mismo texto y cambia solo la descripción. "
            "Si la voz se acerca al español ibérico, prueba el ejemplo mexicano o colombiano. "
            "Usa los textos de prueba de la pantalla principal para escuchar seseo, pausas y dicción. "
            "Para mantener una voz idéntica entre capítulos, crea una muestra breve y usa Clonación por muestra."
        )
        tips.setWordWrap(True)
        tips.setObjectName("muted")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(tips)
        layout.addWidget(buttons)

    def _apply_preset(self):
        preset = VOICE_DESIGN_PRESETS[self.preset_combo.currentData()]
        language = self.preset_language_combo.currentData()
        prompt = preset[language]
        accent = self.accent_combo.currentData()
        if accent == "mexican":
            prompt = prompt.replace("neutral, pan-Hispanic accent", "neutral Mexican Spanish accent")
            prompt = prompt.replace("clean, neutral accent", "clean, neutral Mexican Spanish accent")
            prompt = prompt.replace("soft, neutral accent", "soft, neutral Mexican Spanish accent")
            prompt = prompt.replace("neutral accent", "neutral Mexican Spanish accent")
            prompt = prompt.replace("español latinoamericano neutro", "español mexicano neutro")
            prompt = prompt.replace("español latinoamericano", "español mexicano")
            prompt = prompt.replace("acento neutro limpio", "acento mexicano neutro limpio")
            prompt = prompt.replace("latinoamericano neutro", "mexicano neutro")
        elif accent == "colombian":
            prompt = prompt.replace("neutral, pan-Hispanic accent", "neutral Colombian Spanish accent")
            prompt = prompt.replace("clean, neutral accent", "clean, neutral Colombian Spanish accent")
            prompt = prompt.replace("soft, neutral accent", "soft, neutral Colombian Spanish accent")
            prompt = prompt.replace("neutral accent", "neutral Colombian Spanish accent")
            prompt = prompt.replace("español latinoamericano neutro", "español colombiano neutro")
            prompt = prompt.replace("español latinoamericano", "español colombiano")
            prompt = prompt.replace("acento neutro limpio", "acento colombiano neutro limpio")
            prompt = prompt.replace("latinoamericano neutro", "colombiano neutro")
        self.description_edit.setPlainText(prompt)
        if not self.name_edit.text().strip():
            self.name_edit.setText(preset["name"])

    def _accept_if_valid(self):
        if not self.name_edit.text().strip() or not self.description_edit.toPlainText().strip():
            QMessageBox.information(self, "Perfil incompleto", "Escribe un nombre y una descripción de voz.")
            return
        self.accept()


class VoiceCloneProfileDialog(QDialog):
    def __init__(self, name: str = "", audio_path: str = "", reference_text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Perfil clonado")
        self.resize(700, 560)
        self.name_edit = QLineEdit(name)
        self.audio_path_edit = QLineEdit(audio_path)
        self.input_combo = QComboBox()
        self._populate_input_devices()
        self._recording_alias = "qas_voice_capture"
        self._preview_alias = "qas_voice_preview"
        self._recording = False
        self._previewing = False
        self._temporary_recording: Path | None = None
        self._transcription_worker: TranscriptionWorker | None = None
        self._record_elapsed = QElapsedTimer()
        self._record_timer = QTimer(self)
        self._record_timer.setInterval(250)
        self._record_timer.timeout.connect(self._update_record_timer)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._stop_preview)

        browse = QPushButton("Elegir audio…")
        browse.clicked.connect(self._browse_audio)
        self.record_button = QPushButton("Grabar muestra")
        self.record_button.clicked.connect(self._toggle_recording)
        self.transcribe_button = QPushButton("Transcribir localmente")
        self.transcribe_button.setToolTip("Reconoce el habla en este equipo; el audio no se envía al servidor.")
        self.transcribe_button.clicked.connect(self._start_transcription)
        self.preview_button = QPushButton("Escuchar muestra")
        self.preview_button.clicked.connect(self._toggle_preview)
        self.record_status = QLabel("Puedes elegir un archivo o grabar una muestra con el micrófono.")
        self.record_status.setWordWrap(True)
        self.record_status.setStyleSheet("color:#91a1b2")

        audio_row = QHBoxLayout()
        audio_row.addWidget(self.audio_path_edit, 1)
        audio_row.addWidget(browse)
        self.input_combo.setToolTip("Selecciona el dispositivo de entrada para esta grabación.")
        capture_row = QHBoxLayout()
        capture_row.addWidget(self.record_button)
        capture_row.addWidget(self.preview_button)
        capture_row.addWidget(self.transcribe_button)
        capture_row.addStretch(1)
        self.reference_text_edit = QPlainTextEdit(reference_text)
        self.reference_text_edit.setPlaceholderText("Transcribe exactamente lo que se dice en la muestra…")
        form = QFormLayout()
        form.addRow("Nombre del perfil", self.name_edit)
        form.addRow("Muestra de voz", audio_row)
        form.addRow("Micrófono", self.input_combo)
        form.addRow("Grabación", capture_row)
        form.addRow("", self.record_status)
        form.addRow("Texto hablado en la muestra", self.reference_text_edit)
        hint = QLabel(
            "Usa una grabación clara de 1–30 segundos; se recomiendan 3–10 segundos sin música ni otras voces. "
            "Puedes grabarla aquí con el micrófono que selecciones y escucharla antes de guardarla. "
            "La transcripción se hace localmente en Windows; el audio no se envía al servidor para reconocerlo. "
            "La primera vez descarga un modelo de español de unos 39 MB; después funciona sin conexión. "
            "Revisa y corrige el texto antes de guardar. "
            "La muestra normalizada se guarda en el almacenamiento local de Qwen Audio Studio y se envía al servidor Qwen de la LAN, "
            "donde se procesa en memoria al sintetizar cada fragmento."
        )
        hint.setWordWrap(True)
        self.dialog_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.dialog_buttons.accepted.connect(self._accept_if_valid)
        self.dialog_buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addStretch(1)
        layout.addWidget(self.dialog_buttons)

    def _start_transcription(self):
        if self._transcription_worker is not None and self._transcription_worker.isRunning():
            return
        source = Path(self.audio_path_edit.text().strip())
        if not source.is_file():
            QMessageBox.information(self, "Muestra no disponible", "Graba una muestra o elige un archivo de audio primero.")
            return
        self.transcribe_button.setEnabled(False)
        self.transcribe_button.setText("Transcribiendo…")
        self.record_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.dialog_buttons.setEnabled(False)
        self.record_status.setText("Preparando la transcripción local…")
        worker = TranscriptionWorker(source, self)
        worker.status.connect(self.record_status.setText)
        worker.completed.connect(self._on_transcription_completed)
        worker.failed.connect(self._on_transcription_failed)
        worker.finished.connect(self._on_transcription_finished)
        self._transcription_worker = worker
        worker.start()

    def _on_transcription_completed(self, text: str):
        self.reference_text_edit.setPlainText(text)
        self.record_status.setText("Transcripción lista en este equipo. Revísala y corrige lo necesario.")

    def _on_transcription_failed(self, message: str):
        self.record_status.setText("No se pudo completar la transcripción local.")
        QMessageBox.warning(self, "Transcripción no disponible", message)

    def _on_transcription_finished(self):
        self._transcription_worker = None
        self.transcribe_button.setEnabled(True)
        self.transcribe_button.setText("Transcribir localmente")
        self.record_button.setEnabled(True)
        self.preview_button.setEnabled(True)
        self.dialog_buttons.setEnabled(True)

    def _browse_audio(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Selecciona una muestra de voz",
            "",
            "Audio (*.wav *.mp3 *.m4a *.flac *.ogg *.aac);;Todos los archivos (*.*)",
        )
        if path:
            self._discard_temporary_recording()
            self.audio_path_edit.setText(path)

    def _populate_input_devices(self):
        self.input_combo.clear()
        self.input_combo.addItem("Predeterminado de Windows", None)
        if os.name != "nt":
            return

        class WaveInputCaps(ctypes.Structure):
            _fields_ = [
                ("wMid", ctypes.c_ushort),
                ("wPid", ctypes.c_ushort),
                ("vDriverVersion", ctypes.c_uint),
                ("szPname", ctypes.c_wchar * 32),
                ("dwFormats", ctypes.c_uint),
                ("wChannels", ctypes.c_ushort),
                ("wReserved1", ctypes.c_ushort),
                ("dwSupport", ctypes.c_uint),
            ]

        winmm = ctypes.windll.winmm
        winmm.waveInGetNumDevs.restype = ctypes.c_uint
        winmm.waveInGetDevCapsW.argtypes = [
            ctypes.c_size_t,
            ctypes.POINTER(WaveInputCaps),
            ctypes.c_uint,
        ]
        winmm.waveInGetDevCapsW.restype = ctypes.c_uint
        for device_id in range(winmm.waveInGetNumDevs()):
            caps = WaveInputCaps()
            result = winmm.waveInGetDevCapsW(device_id, ctypes.byref(caps), ctypes.sizeof(caps))
            if result == 0:
                device_name = caps.szPname.strip() or f"Micrófono {device_id + 1}"
                self.input_combo.addItem(f"{device_name} · dispositivo {device_id + 1}", device_id)

    def _toggle_recording(self):
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        try:
            if os.name != "nt":
                raise RuntimeError("La grabación desde el micrófono está disponible en Windows.")
            self._discard_temporary_recording()
            self._mci(f"open new type waveaudio alias {self._recording_alias}")
            self._mci(f"set {self._recording_alias} time format ms")
            device_id = self.input_combo.currentData()
            if device_id is not None:
                self._mci(f"set {self._recording_alias} input {int(device_id)}")
            # Keep the capture device's native format. Forcing 16-bit/stereo/44.1 kHz
            # makes MCI reject inputs that don't support that exact combination;
            # normalize_reference_audio converts the saved WAV to Qwen's format.
            self._mci(f"record {self._recording_alias}")
            self._recording = True
            self._record_elapsed.start()
            self._record_timer.start()
            self.record_button.setText("Detener grabación")
            self.record_status.setText(f"Grabando desde: {self.input_combo.currentText()} · máximo 30 segundos")
        except Exception as exc:
            self._close_mci(self._recording_alias)
            QMessageBox.warning(self, "No se pudo iniciar la grabación", str(exc))

    @staticmethod
    def _mci(command: str):
        winmm = ctypes.windll.winmm
        result = winmm.mciSendStringW(command, None, 0, None)
        if result:
            message = ctypes.create_unicode_buffer(256)
            winmm.mciGetErrorStringW(result, message, len(message))
            raise RuntimeError(message.value or f"Error Multimedia de Windows ({result}).")

    @classmethod
    def _close_mci(cls, alias: str):
        if os.name == "nt":
            ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, None)
            ctypes.windll.winmm.mciSendStringW(f"close {alias}", None, 0, None)

    def _update_record_timer(self):
        elapsed = self._record_elapsed.elapsed() / 1000
        self.record_status.setText(f"Grabando… {elapsed:.1f} / 30.0 s")
        if elapsed >= 30:
            self._stop_recording()

    def _stop_recording(self):
        if not self._recording:
            return
        elapsed = self._record_elapsed.elapsed() / 1000
        self._record_timer.stop()
        self._recording = False
        self.record_button.setText("Grabar de nuevo")
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="qas-voice-", suffix=".wav", delete=False) as temporary:
                temporary_path = Path(temporary.name)
            temporary_path.unlink()
            self._mci(f"stop {self._recording_alias}")
            self._mci(f'save {self._recording_alias} "{temporary_path}"')
            self._close_mci(self._recording_alias)
            self._temporary_recording = temporary_path
            self.audio_path_edit.setText(str(temporary_path))
            if elapsed < 1 or elapsed > 30 or temporary_path.stat().st_size < 48:
                self.record_status.setText("La muestra debe durar al menos un segundo. Graba otra vez.")
            else:
                self.record_status.setText(f"Muestra grabada · {elapsed:.1f} s. Escúchala y completa la transcripción.")
        except (OSError, RuntimeError) as exc:
            self._close_mci(self._recording_alias)
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            if self._temporary_recording is not None:
                self._temporary_recording.unlink(missing_ok=True)
                self._temporary_recording = None
            QMessageBox.warning(self, "No se pudo preparar la grabación", str(exc))

    def _toggle_preview(self):
        if self._previewing:
            self._stop_preview()
            return
        path = Path(self.audio_path_edit.text().strip())
        if not path.is_file():
            QMessageBox.information(self, "Muestra no disponible", "Graba una muestra o elige un archivo de audio primero.")
            return
        try:
            if os.name != "nt":
                raise RuntimeError("La escucha integrada está disponible en Windows.")
            self._mci(f'open "{path}" alias {self._preview_alias}')
            self._mci(f"play {self._preview_alias}")
            self._previewing = True
            self.preview_button.setText("Detener escucha")
            self._preview_timer.start(30000)
        except Exception as exc:
            self._close_mci(self._preview_alias)
            QMessageBox.warning(self, "No se pudo reproducir la muestra", str(exc))

    def _stop_preview(self):
        self._preview_timer.stop()
        self._close_mci(self._preview_alias)
        self._previewing = False
        self.preview_button.setText("Escuchar muestra")

    def _discard_temporary_recording(self):
        if self._temporary_recording is not None:
            self._temporary_recording.unlink(missing_ok=True)
            self._temporary_recording = None

    def cleanup_capture(self):
        if self._recording:
            self._record_timer.stop()
            self._recording = False
            self._close_mci(self._recording_alias)
        self._stop_preview()
        self._discard_temporary_recording()

    def reject(self):
        if self._transcription_worker is not None and self._transcription_worker.isRunning():
            QMessageBox.information(self, "Transcripción en curso", "Espera a que termine la transcripción local antes de cerrar esta ventana.")
            return
        self.cleanup_capture()
        super().reject()

    def closeEvent(self, event):
        if self._transcription_worker is not None and self._transcription_worker.isRunning():
            event.ignore()
            QMessageBox.information(self, "Transcripción en curso", "Espera a que termine la transcripción local antes de cerrar esta ventana.")
            return
        self.cleanup_capture()
        super().closeEvent(event)

    def _accept_if_valid(self):
        if self._recording:
            self._stop_recording()
        if not self.name_edit.text().strip():
            QMessageBox.information(self, "Perfil incompleto", "Escribe un nombre para la voz.")
            return
        if not self.audio_path_edit.text().strip() or not Path(self.audio_path_edit.text()).is_file():
            QMessageBox.information(self, "Falta la muestra", "Selecciona un archivo de audio válido.")
            return
        if not self.reference_text_edit.toPlainText().strip():
            QMessageBox.information(self, "Falta la transcripción", "Escribe exactamente el texto hablado en la muestra.")
            return
        self.accept()


class FragmentDialog(QDialog):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Editar fragmento")
        self.resize(720, 480)
        self.editor = QPlainTextEdit(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.editor)
        layout.addWidget(buttons)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = ProjectStore(DEFAULT_ROOT)
        self.settings = self.store.load_settings()
        self.profiles = self.store.load_profiles()
        self.project: dict | None = None
        self.worker: GenerationWorker | None = None
        self.segment_worker: SegmentWorker | None = None
        self.connection_worker: ConnectionCheck | None = None
        self.capabilities: dict = {}
        self._dirty = False
        self.book_chapters: list[str] = []
        self._book_queue_active = False
        self._book_queue_paths: list[str] = []
        self._book_queue_index = 0
        self._book_queue_work = ""
        self._book_queue_profile: dict | None = None
        self._book_queue_waiting_for_segment_finish = False
        self._book_queue_advance_pending = False
        self._book_queue_stop_requested = False
        self.setWindowTitle("Qwen Audio Studio")
        self.resize(1220, 840)
        self.setMinimumSize(680, 480)
        self._build_ui()
        self._load_profiles()
        self._refresh_recent_projects()
        self._apply_settings()
        self._set_text("")
        if self.recent_projects:
            try:
                self._display_project(self.store.load_project(self.recent_projects[0]))
            except (OSError, json.JSONDecodeError, KeyError):
                pass
        QTimer.singleShot(250, self.check_connection)

    def _build_ui(self):
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background: #171d25;
                color: #dce5ee;
                font-family: "Segoe UI";
                font-size: 9pt;
            }
            QLabel { background: transparent; color: #dce5ee; }
            QLabel#title { font-size: 18pt; font-weight: 750; color: #edf4fa; }
            QLabel#subtitle, QLabel#muted { color: #91a1b2; }
            QLabel#connectionBadge {
                background: #263d46; color: #c8e8e2;
                border: 1px solid #365b62; border-radius: 12px;
                padding: 6px 11px; font-size: 8pt; font-weight: 650;
            }
            QFrame#card, QGroupBox {
                background: #202a35; border: 1px solid #344251; border-radius: 12px;
            }
            QFrame#appHeader {
                background: #101c27; border: 1px solid #263b49; border-radius: 13px;
            }
            QLabel#brandMark {
                background: #25a092; color: #ffffff; border-radius: 10px;
                font-size: 10pt; font-weight: 800;
            }
            QLabel#headerTitle {
                background: transparent; color: #f4f8fb; font-size: 15pt; font-weight: 750;
            }
            QLabel#headerSubtitle { background: transparent; color: #a9bdc9; font-size: 8pt; }
            QGroupBox {
                margin-top: 12px; padding: 15px 12px 10px 12px; font-weight: 700;
            }
            QGroupBox::title {
                subcontrol-origin: margin; left: 13px; padding: 0 6px; color: #b8c8d5;
            }
            QTabWidget::pane { border: 0; background: transparent; top: 2px; }
            QTabBar::tab {
                background: #273440; color: #aab9c6; border: 1px solid transparent;
                border-radius: 8px; padding: 8px 15px; margin: 2px 5px 5px 0;
                min-width: 76px; font-weight: 600;
            }
            QTabBar::tab:hover { background: #334452; color: #e0ebf2; }
            QTabBar::tab:selected {
                background: #214b49; color: #83d8c9; border-color: #34776d; font-weight: 750;
            }
            QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QTableWidget,
            QTableView, QAbstractItemView {
                background: #151e28; color: #e0e8f0;
                border: 1px solid #3a4a59; border-radius: 8px;
                padding: 7px 10px;
                selection-background-color: #28665f; selection-color: #ffffff;
            }
            QLineEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover {
                border-color: #58717f;
            }
            QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {
                border: 1px solid #39a99a;
            }
            QPlainTextEdit { padding: 10px; }
            QPlainTextEdit#segmentPreview { background: #1a2530; border-color: #344251; }
            QComboBox::drop-down { border: 0; width: 24px; }
            QComboBox QAbstractItemView {
                background: #202a35; color: #e0e8f0; selection-background-color: #28665f;
                border: 1px solid #3a4a59;
            }
            QPushButton {
                background: #293642; color: #d7e2eb; border: 1px solid #40515f;
                border-radius: 8px; padding: 8px 14px; min-height: 20px; font-weight: 650;
            }
            QPushButton:hover { background: #354653; border-color: #58717f; color: #ffffff; }
            QPushButton:pressed { background: #1d4e4a; }
            QPushButton:disabled {
                color: #71808c; background: #222c36; border-color: #303d49;
            }
            QPushButton#primary {
                background: #11877b; color: #ffffff; border-color: #11877b;
                padding: 9px 16px; font-weight: 750;
            }
            QPushButton#primary:hover { background: #159b8d; border-color: #159b8d; }
            QPushButton#primary:pressed { background: #0a625a; }
            QPushButton#secondary {
                background: #203f40; color: #8bd5c8; border-color: #35645e;
            }
            QPushButton#secondary:hover { background: #28514e; }
            QHeaderView::section {
                background: #273440; color: #b9c8d4; padding: 9px 8px;
                border: 0; border-bottom: 1px solid #3a4a59; font-weight: 700;
            }
            QPushButton#navButton {
                background: transparent; color: #c0d0d9; border: 0;
                border-radius: 7px; padding: 8px 12px; font-weight: 700;
            }
            QPushButton#navButton:hover { background: rgba(255,255,255,0.10); }
            QPushButton#navButton:checked {
                background: #263f45; color: #83d8c9;
            }
            QTableWidget {
                alternate-background-color: #1b2631; gridline-color: transparent;
                border-color: #344251; padding: 3px;
            }
            QTableWidget::item { padding: 5px; background: transparent; color: #e0e8f0; }
            QTableWidget::item:selected { background: #28544f; color: #e7f8f4; }
            QAbstractItemView::item { background: transparent; color: #e0e8f0; }
            QAbstractItemView::item:selected { background: #28544f; color: #e7f8f4; }
            QTableCornerButton::section { background: #273440; border: 0; }
            QSplitter::handle { background: #344251; }
            QScrollBar:vertical { background: transparent; width: 10px; margin: 3px; }
            QScrollBar::handle:vertical {
                background: #526574; border-radius: 5px; min-height: 28px;
            }
            QScrollBar::handle:vertical:hover { background: #6b8190; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QProgressBar {
                background: #2a3743; border: 0; border-radius: 5px;
                height: 9px; text-align: center; color: #dce5ee;
            }
            QProgressBar::chunk { background: #20a092; border-radius: 5px; }
            QStatusBar {
                background: #171d25; color: #91a1b2;
                border-top: 1px solid #303d49; padding: 3px 6px;
            }
            QToolTip { background: #263440; color: #edf4fa; border: 1px solid #526574; }
            """
        )
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(14, 9, 14, 7)
        outer.setSpacing(5)
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        outer.addWidget(self.tabs, 1)

        main_tab = QWidget()
        main_tab_layout = QVBoxLayout(main_tab)
        main_tab_layout.setContentsMargins(0, 0, 0, 0)
        main_scroll = QScrollArea()
        main_scroll.setWidgetResizable(True)
        main_scroll.setFrameShape(QFrame.Shape.NoFrame)
        main_content = QWidget()
        root = QVBoxLayout(main_content)
        root.setContentsMargins(4, 5, 4, 5)
        root.setSpacing(9)
        workspace = QHBoxLayout()
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(10)
        project_column = QVBoxLayout()
        project_column.setContentsMargins(0, 0, 0, 0)
        project_column.setSpacing(9)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(9)

        header = QFrame()
        header.setObjectName("appHeader")
        header_layout = QGridLayout(header)
        header_layout.setContentsMargins(13, 7, 13, 7)
        header_layout.setHorizontalSpacing(10)
        header_layout.setColumnStretch(0, 1)
        header_layout.setColumnStretch(1, 1)
        header_layout.setColumnStretch(2, 1)

        nav_box = QHBoxLayout()
        nav_box.setSpacing(6)
        nav_buttons = []
        for index, label in enumerate(("Síntesis", "Audio", "Ajustes")):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda checked=False, tab_index=index: self.tabs.setCurrentIndex(tab_index))
            nav_box.addWidget(button)
            nav_buttons.append(button)
        nav_box.addStretch(1)
        self.tabs.currentChanged.connect(
            lambda index: [button.setChecked(i == index) for i, button in enumerate(nav_buttons)]
        )
        header_layout.addLayout(nav_box, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Qwen Audio Studio")
        title.setObjectName("headerTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel("Prepara el capítulo y genera su narración")
        subtitle.setObjectName("headerSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header_layout.addLayout(title_box, 0, 1, Qt.AlignmentFlag.AlignCenter)

        actions_box = QHBoxLayout()
        actions_box.setSpacing(10)
        self.full_synthesis_button = QPushButton("Síntesis completa")
        self.full_synthesis_button.setToolTip("Sintetizar un texto completo en una sola solicitud con una voz clonada.")
        self.full_synthesis_button.clicked.connect(self.open_full_synthesis)
        actions_box.addWidget(self.full_synthesis_button)
        self.connection_badge = QLabel("Servidor · comprobando")
        self.connection_badge.setObjectName("connectionBadge")
        actions_box.addWidget(self.connection_badge)
        header_layout.addLayout(actions_box, 0, 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        outer.insertWidget(0, header)

        project_card = QGroupBox("Proyecto")
        project_card.setMaximumWidth(820)
        project_layout = QVBoxLayout(project_card)
        project_layout.setContentsMargins(12, 13, 12, 10)
        project_layout.setSpacing(8)
        project_fields = QVBoxLayout()
        project_fields.setContentsMargins(0, 0, 0, 0)
        project_fields.setSpacing(4)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Modo"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Normal", "normal")
        self.mode_combo.addItem("Libro", "book")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.mode_combo.setMaximumWidth(180)
        mode_row.addWidget(self.mode_combo)
        mode_row.addStretch(1)
        project_fields.addLayout(mode_row)
        work_label = QLabel("Título del proyecto")
        self.work_edit = QLineEdit()
        self.work_edit.setPlaceholderText("Escribe el título del proyecto")
        self.work_edit.setMaximumWidth(250)
        chapter_label = QLabel("Nombre del capítulo")
        self.chapter_edit = QLineEdit()
        self.chapter_edit.setPlaceholderText("Escribe el nombre del capítulo")
        self.chapter_edit.setMaximumWidth(250)
        self.work_edit.textChanged.connect(self._mark_dirty)
        self.chapter_edit.textChanged.connect(self._mark_dirty)

        self.open_txt_button = QPushButton("Cargar archivo…")
        self.open_txt_button.setToolTip("Importar texto desde TXT, PDF, DOCX, EPUB, ODT, HTML, RTF y más")
        self.open_txt_button.clicked.connect(self.open_txt)
        self.open_project_button = QPushButton("Abrir")
        self.open_project_button.setToolTip("Abrir un proyecto guardado")
        self.open_project_button.clicked.connect(self.open_project)
        self.save_project_button = QPushButton("Guardar")
        self.save_project_button.clicked.connect(self.save_project)

        work_row = QHBoxLayout()
        work_row.setContentsMargins(0, 0, 0, 0)
        work_row.setSpacing(6)
        work_row.addWidget(self.work_edit, 1)
        work_row.addWidget(self.open_txt_button)

        chapter_row = QHBoxLayout()
        chapter_row.setContentsMargins(0, 0, 0, 0)
        chapter_row.setSpacing(6)
        chapter_row.addWidget(self.chapter_edit, 1)
        chapter_row.addWidget(self.open_project_button)
        chapter_row.addWidget(self.save_project_button)

        project_fields.addWidget(work_label)
        project_fields.addLayout(work_row)
        project_fields.addWidget(chapter_label)
        project_fields.addLayout(chapter_row)
        project_layout.addLayout(project_fields)

        self.book_chapters_panel = QWidget()
        book_chapters_layout = QVBoxLayout(self.book_chapters_panel)
        book_chapters_layout.setContentsMargins(0, 2, 0, 2)
        book_chapters_layout.setSpacing(5)
        book_chapters_header = QHBoxLayout()
        book_chapters_header.addWidget(QLabel("Capítulos del libro"))
        self.add_book_chapters_button = QPushButton("Seleccionar capítulos…")
        self.add_book_chapters_button.clicked.connect(self.add_book_chapters)
        book_chapters_header.addWidget(self.add_book_chapters_button)
        book_chapters_layout.addLayout(book_chapters_header)
        self.book_chapters_list = QListWidget()
        self.book_chapters_list.setMaximumHeight(105)
        self.book_chapters_list.currentItemChanged.connect(self.select_book_chapter)
        book_chapters_layout.addWidget(self.book_chapters_list)
        project_layout.addWidget(self.book_chapters_panel)
        self.book_chapters_panel.hide()

        output_row = QHBoxLayout()
        output_label = QLabel("Guardar WAV y MP3 en")
        output_label.setObjectName("muted")
        self.output_dir_display = QLineEdit(str(self.settings.get("audio_output_dir", DEFAULT_AUDIO_OUTPUT)))
        self.output_dir_display.setReadOnly(True)
        self.output_dir_display.setToolTip(self.output_dir_display.text())
        self.output_dir_display.setMinimumWidth(100)
        self.output_dir_display.setMaximumWidth(440)
        self.output_dir_button = QPushButton("Cambiar carpeta…")
        self.output_dir_button.setMaximumWidth(180)
        self.output_dir_button.clicked.connect(self.choose_output_directory)
        output_row.addWidget(output_label)
        output_row.addWidget(self.output_dir_display, 1)
        output_row.addWidget(self.output_dir_button)
        project_layout.addLayout(output_row)

        project_column.addWidget(project_card, 0)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("Escribe o pega aquí el texto que quieres sintetizar…")
        self.text_edit.textChanged.connect(self._on_text_changed)
        self.text_edit.setMinimumHeight(0)
        text_panel = QFrame()
        text_panel.setObjectName("card")
        text_layout = QVBoxLayout(text_panel)
        text_layout.setContentsMargins(12, 10, 12, 12)
        text_layout.setSpacing(8)
        text_heading = QHBoxLayout()
        text_heading.addWidget(QLabel("Texto del capítulo"))
        text_heading.addStretch(1)
        text_heading.addWidget(QLabel("Voz"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(0)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        self.profile_combo.currentIndexChanged.connect(self._mark_dirty)
        text_heading.addWidget(self.profile_combo, 1)
        self.voice_mode_label = QLabel("VoiceDesign")
        self.voice_mode_label.setObjectName("muted")
        text_heading.addWidget(self.voice_mode_label)
        self.text_count = QLabel("0 caracteres · 0 palabras")
        self.text_count.setObjectName("muted")
        text_heading.addWidget(self.text_count)
        text_layout.addLayout(text_heading)
        text_layout.addWidget(self.text_edit, 1)
        text_column.addWidget(text_panel, 1)

        segment_card = QFrame()
        segment_card.setObjectName("card")
        segment_layout = QVBoxLayout(segment_card)
        segment_layout.setContentsMargins(10, 8, 10, 10)
        segment_layout.setSpacing(6)
        segment_heading = QHBoxLayout()
        segment_title = QLabel("Fragmentación")
        segment_title.setStyleSheet("font-weight:700; font-size:11pt; color:#dce5ee")
        segment_heading.addWidget(segment_title)
        self.segment_summary = QLabel("Aún no has dividido el texto")
        self.segment_summary.setObjectName("muted")
        segment_heading.addWidget(self.segment_summary, 1)
        self.split_button = QPushButton("Dividir texto")
        self.split_button.clicked.connect(self.split_text)
        segment_heading.addWidget(self.split_button)
        segment_layout.addLayout(segment_heading)

        segment_area = QSplitter(Qt.Orientation.Horizontal)
        self.segment_table = QTableWidget(0, 3)
        self.segment_table.setHorizontalHeaderLabels(["Fragmento", "Tokens", "Estado"])
        self.segment_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.segment_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.segment_table.setWordWrap(False)
        self.segment_table.setAlternatingRowColors(True)
        self.segment_table.setShowGrid(False)
        self.segment_table.verticalHeader().setVisible(False)
        self.segment_table.horizontalHeader().setStretchLastSection(True)
        self.segment_table.setColumnWidth(0, 110)
        self.segment_table.setColumnWidth(1, 75)
        self.segment_table.currentCellChanged.connect(self._show_segment_preview)
        self.segment_table.cellDoubleClicked.connect(lambda *_: self.edit_segment())
        segment_area.addWidget(self.segment_table)

        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(8, 0, 0, 0)
        preview_header = QHBoxLayout()
        self.segment_preview_title = QLabel("Vista previa del fragmento")
        self.segment_preview_title.setStyleSheet("font-weight:600")
        preview_header.addWidget(self.segment_preview_title, 1)
        self.edit_segment_button = QPushButton("Editar fragmento")
        self.edit_segment_button.clicked.connect(self.edit_segment)
        preview_header.addWidget(self.edit_segment_button)
        preview_layout.addLayout(preview_header)
        self.segment_preview = QPlainTextEdit()
        self.segment_preview.setObjectName("segmentPreview")
        self.segment_preview.setReadOnly(True)
        self.segment_preview.setPlaceholderText("Al dividir el capítulo, selecciona un fragmento para revisar exactamente qué texto contiene.")
        preview_layout.addWidget(self.segment_preview, 1)
        segment_area.addWidget(preview_panel)
        segment_area.setSizes([300, 820])
        segment_layout.addWidget(segment_area, 1)
        project_column.addWidget(segment_card, 1)
        project_column.setStretch(1, 1)
        workspace.addLayout(project_column, 0)
        workspace.addLayout(text_column, 1)
        root.addLayout(workspace, 1)

        generation_group = QGroupBox("Generación")
        generation_layout = QVBoxLayout(generation_group)
        generation_layout.setContentsMargins(14, 10, 14, 10)
        generation_layout.setSpacing(6)
        generation_row = QHBoxLayout()
        self.generate_button = QPushButton("Generar narración")
        self.generate_button.setObjectName("primary")
        self.generate_button.setMinimumWidth(190)
        self.generate_button.setMaximumWidth(240)
        self.generate_button.clicked.connect(self.start_generation)
        self.retry_button = QPushButton("Reintentar")
        self.retry_button.setToolTip("Reintentar el fragmento seleccionado si terminó con error")
        self.retry_button.clicked.connect(self.retry_selected)
        self.stop_button = QPushButton("Detener tras el actual")
        self.stop_button.setObjectName("secondary")
        self.stop_button.setToolTip("Detener la cola cuando termine el fragmento que está generándose")
        self.stop_button.clicked.connect(self.stop_after_current)
        self.stop_button.setEnabled(False)
        generation_row.addWidget(self.generate_button)
        generation_row.addStretch(1)
        generation_row.addWidget(self.retry_button)
        generation_row.addWidget(self.stop_button)
        generation_layout.addLayout(generation_row)
        progress_row = QHBoxLayout()
        self.generation_status = QLabel("Listo para generar")
        self.generation_status.setObjectName("muted")
        self.generation_status.setWordWrap(True)
        progress_row.addWidget(self.generation_status, 1)
        self.generation_count = QLabel("0 / 0")
        self.generation_count.setObjectName("muted")
        progress_row.addWidget(self.generation_count)
        generation_layout.addLayout(progress_row)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        generation_layout.addWidget(self.progress_bar)
        text_column.addWidget(generation_group, 0)
        main_scroll.setWidget(main_content)
        main_tab_layout.setSpacing(6)
        main_tab_layout.addWidget(main_scroll, 1)
        self.tabs.addTab(main_tab, "Síntesis")

        audio_tab = QWidget()
        audio_layout = QVBoxLayout(audio_tab)
        audio_layout.setContentsMargins(14, 12, 14, 10)
        audio_layout.setSpacing(9)
        audio_title = QLabel("Audio del capítulo")
        audio_title.setObjectName("title")
        audio_layout.addWidget(audio_title)
        audio_subtitle = QLabel("Revisa los resultados, crea el WAV maestro y exporta una copia MP3.")
        audio_subtitle.setObjectName("subtitle")
        audio_layout.addWidget(audio_subtitle)

        audio_group = QGroupBox("Archivos de audio")
        audio_group_layout = QVBoxLayout(audio_group)
        self.audio_info = QLabel("Completa la síntesis para revisar el audio del capítulo.")
        self.audio_info.setWordWrap(True)
        self.audio_info.setObjectName("muted")
        audio_group_layout.addWidget(self.audio_info)
        audio_actions = QHBoxLayout()
        self.play_button = QPushButton("Reproducir seleccionado")
        self.play_button.clicked.connect(self.play_selected)
        self.join_button = QPushButton("Unir capítulo WAV")
        self.join_button.clicked.connect(self.join_chapter)
        self.mp3_button = QPushButton("Exportar MP3")
        self.mp3_button.clicked.connect(self.export_chapter_mp3)
        audio_actions.addWidget(self.play_button)
        audio_actions.addWidget(self.join_button)
        audio_actions.addWidget(self.mp3_button)
        audio_actions.addStretch(1)
        audio_group_layout.addLayout(audio_actions)
        self.audio_wav_label = QLabel("WAV maestro: todavía no creado")
        self.audio_mp3_label = QLabel("Exportación MP3: todavía no creada")
        for label in (self.audio_wav_label, self.audio_mp3_label):
            label.setWordWrap(True)
            label.setObjectName("muted")
        audio_group_layout.addWidget(self.audio_wav_label)
        audio_group_layout.addWidget(self.audio_mp3_label)

        destination_group = QGroupBox("Carpeta de salida")
        destination_layout = QVBoxLayout(destination_group)
        destination_hint = QLabel("La carpeta seleccionada en Síntesis se usa para guardar los próximos WAV y MP3.")
        destination_hint.setWordWrap(True)
        destination_hint.setObjectName("muted")
        self.audio_output_label = QLabel("")
        self.audio_output_label.setWordWrap(True)
        self.audio_output_label.setStyleSheet("font-weight:600; color:#dce5ee")
        self.open_output_button = QPushButton("Abrir carpeta")
        self.open_output_button.clicked.connect(self.open_audio_output_folder)
        destination_layout.addWidget(destination_hint)
        destination_layout.addWidget(self.audio_output_label)
        destination_layout.addStretch(1)
        destination_layout.addWidget(self.open_output_button)

        audio_cards = QHBoxLayout()
        audio_cards.setSpacing(14)
        audio_cards.addWidget(audio_group, 2)
        audio_cards.addWidget(destination_group, 1)
        audio_layout.addLayout(audio_cards)
        audio_layout.addStretch(1)
        audio_scroll = QScrollArea()
        audio_scroll.setWidgetResizable(True)
        audio_scroll.setFrameShape(QFrame.Shape.NoFrame)
        audio_scroll.setWidget(audio_tab)
        audio_tab_wrapper = QWidget()
        audio_wrapper_layout = QVBoxLayout(audio_tab_wrapper)
        audio_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        audio_wrapper_layout.addWidget(audio_scroll)
        self.tabs.addTab(audio_tab_wrapper, "Audio")

        settings_tab = QWidget()
        settings_layout = QVBoxLayout(settings_tab)
        settings_layout.setContentsMargins(14, 12, 14, 10)
        settings_layout.setSpacing(9)
        settings_title = QLabel("Ajustes")
        settings_title.setObjectName("title")
        settings_layout.addWidget(settings_title)

        connection_group = QGroupBox("Servidor de síntesis")
        connection_form = QFormLayout(connection_group)
        address_row = QHBoxLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("IP o nombre del servidor")
        self.host_edit.setMaximumWidth(260)
        self.port_edit = QSpinBox()
        self.port_edit.setRange(1, 65535)
        self.port_edit.setMaximumWidth(110)
        address_row.addWidget(self.host_edit, 1)
        address_row.addWidget(QLabel("Puerto"))
        address_row.addWidget(self.port_edit)
        self.check_button = QPushButton("Comprobar conexión")
        self.check_button.clicked.connect(self.check_connection)
        self.connection_status = QLabel("Sin comprobar")
        self.connection_status.setWordWrap(True)
        self.save_settings_button = QPushButton("Guardar ajustes")
        self.save_settings_button.clicked.connect(self.save_settings)
        address_row.addWidget(self.check_button)
        connection_form.addRow("Dirección", address_row)
        connection_form.addRow("Estado", self.connection_status)
        connection_form.addRow("", self.save_settings_button)
        settings_layout.addWidget(connection_group)

        segmentation_group = QGroupBox("Segmentación")
        segmentation_layout = QFormLayout(segmentation_group)
        self.target_tokens = QSpinBox()
        self.target_tokens.setRange(100, 30000)
        self.target_tokens.setSingleStep(100)
        self.target_tokens.setMaximumWidth(150)
        segmentation_layout.addRow("Objetivo por fragmento (tokens)", self.target_tokens)
        segmentation_layout.addRow("", QLabel("El conteo usa el tokenizador real del modelo. Se priorizan párrafos y límites de oración."))
        settings_layout.addWidget(segmentation_group)

        voice_group = QGroupBox("Perfil de voz seleccionado")
        voice_layout = QVBoxLayout(voice_group)
        self.profile_description = QPlainTextEdit()
        self.profile_description.setReadOnly(True)
        self.profile_description.setMinimumHeight(90)
        voice_layout.addWidget(self.profile_description)
        voice_buttons = QHBoxLayout()
        self.add_profile_button = QPushButton("Crear perfil")
        self.add_profile_button.clicked.connect(self.add_profile)
        self.edit_profile_button = QPushButton("Editar perfil")
        self.edit_profile_button.clicked.connect(self.edit_profile)
        self.add_clone_profile_button = QPushButton("Clonar voz…")
        self.add_clone_profile_button.clicked.connect(self.add_clone_profile)
        voice_buttons.addWidget(self.add_profile_button)
        voice_buttons.addWidget(self.edit_profile_button)
        voice_buttons.addWidget(self.add_clone_profile_button)
        voice_buttons.addStretch(1)
        voice_layout.addLayout(voice_buttons)
        settings_layout.addWidget(voice_group)
        settings_layout.addStretch(1)
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_scroll.setWidget(settings_tab)
        settings_tab_wrapper = QWidget()
        settings_wrapper_layout = QVBoxLayout(settings_tab_wrapper)
        settings_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        settings_wrapper_layout.addWidget(settings_scroll)
        self.tabs.addTab(settings_tab_wrapper, "Ajustes")
        self.statusBar().showMessage("Listo")

    def _apply_settings(self):
        self.host_edit.setText(str(self.settings.get("server_host", "10.0.0.81")))
        self.port_edit.setValue(int(self.settings.get("server_port", 8766)))
        self.target_tokens.setValue(int(self.settings.get("fragment_target_tokens", 1500)))
        self._update_output_dir_display()

    def _load_profiles(self, keep_id: str | None = None):
        self.profiles = self.store.load_profiles()
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for profile in self.profiles:
            label = profile["name"] + (" · clonada" if profile.get("mode") == "voice_clone" else "")
            self.profile_combo.addItem(label, profile["id"])
        index = self.profile_combo.findData(keep_id) if keep_id else 0
        self.profile_combo.setCurrentIndex(max(0, index))
        self.profile_combo.blockSignals(False)
        self._on_profile_changed()

    def selected_profile(self) -> dict | None:
        profile_id = self.profile_combo.currentData()
        return next((profile for profile in self.profiles if profile.get("id") == profile_id), None)

    def _on_profile_changed(self, *_):
        profile = self.selected_profile()
        if not profile:
            self.profile_description.clear()
            self.voice_mode_label.setText("Sin perfil de voz")
        elif profile.get("mode") == "voice_clone":
            duration = float(profile.get("reference_duration_seconds", 0))
            self.voice_mode_label.setText("Clonación por muestra")
            self.profile_description.setPlainText(
                f"Perfil de clonación · muestra de {duration:.1f} segundos\n\n"
                f"Transcripción de la muestra:\n{profile.get('reference_text', '')}\n\n"
                f"Audio guardado en Windows: {profile.get('reference_audio_path', '')}"
            )
        else:
            self.voice_mode_label.setText("VoiceDesign")
            self.profile_description.setPlainText(profile.get("description", ""))

    def _on_text_changed(self):
        self._set_text(self.text_edit.toPlainText())
        self._dirty = True

    def _mark_dirty(self, *_):
        if self.project is not None:
            self._dirty = True

    def _set_text(self, text: str):
        words = len(text.split())
        self.text_count.setText(f"{len(text):,} caracteres · {words:,} palabras")

    def _server_address(self) -> ServerAddress:
        return ServerAddress(self.host_edit.text(), self.port_edit.value())

    def check_connection(self):
        if self.connection_worker and self.connection_worker.isRunning():
            return
        self.connection_status.setText("Comprobando…")
        self.connection_status.setStyleSheet("color:#91a1b2")
        self.connection_badge.setText("Servidor · comprobando…")
        self.connection_badge.setStyleSheet("color:#91a1b2")
        self.check_button.setEnabled(False)
        self.connection_worker = ConnectionCheck(self.host_edit.text(), self.port_edit.value())
        self.connection_worker.result.connect(self._connection_result)
        self.connection_worker.finished.connect(lambda: self.check_button.setEnabled(True))
        self.connection_worker.start()

    def _connection_result(self, ok: bool, message: str, capabilities: dict):
        self.capabilities = capabilities or {}
        self.connection_status.setText(message)
        color = "#127c76" if ok else "#a43c39"
        self.connection_status.setStyleSheet(f"color:{color}; font-weight:600")
        model = self.capabilities.get("model_id") or self.capabilities.get("model")
        badge = f"Servidor conectado · {model}" if ok and model else ("Servidor conectado" if ok else "Servidor sin conexión")
        self.connection_badge.setText(badge)
        self.connection_badge.setStyleSheet(f"color:{color}; font-weight:600")
        safe_limit = self.capabilities.get("safe_input_tokens")
        if safe_limit:
            self.target_tokens.setMaximum(max(100, min(30000, int(safe_limit))))
            if self.target_tokens.value() > safe_limit:
                self.target_tokens.setValue(int(safe_limit))

    def save_settings(self):
        try:
            address = self._server_address()
            output_dir = Path(self.output_dir_display.text().strip()).expanduser()
            output_dir.mkdir(parents=True, exist_ok=True)
            if not output_dir.is_dir():
                raise ValueError("La carpeta de salida seleccionada no está disponible.")
            settings = {
                "server_host": address.host,
                "server_port": address.port,
                "fragment_target_tokens": self.target_tokens.value(),
                "audio_output_dir": str(output_dir.resolve()),
            }
            self.store.save_settings(settings)
            self.settings = settings
            if self.project:
                self.project["audio_output_dir"] = str(output_dir.resolve())
                self.store.save_project(self.project)
                self._update_audio_details()
            self._update_output_dir_display()
            self.statusBar().showMessage("Ajustes guardados. Los audios existentes conservan su ubicación.", 5000)
        except Exception as exc:
            QMessageBox.warning(self, "No se guardaron los ajustes", str(exc))

    def choose_output_directory(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "Generación en curso", "Espera a que termine la generación antes de cambiar la carpeta de salida.")
            return
        current = Path(self.output_dir_display.text().strip() or DEFAULT_AUDIO_OUTPUT)
        selected = QFileDialog.getExistingDirectory(self, "Elegir carpeta para WAV y MP3", str(current))
        if not selected:
            return
        try:
            output_dir = Path(selected).expanduser().resolve()
            output_dir.mkdir(parents=True, exist_ok=True)
            settings = {**self.settings, "audio_output_dir": str(output_dir)}
            self.store.save_settings(settings)
            self.settings = settings
            if self.project:
                self.project["audio_output_dir"] = str(output_dir)
                self.store.save_project(self.project)
                self._update_audio_details()
            self._update_output_dir_display()
            self.statusBar().showMessage("Carpeta actualizada. Los archivos existentes no se movieron.", 5000)
        except OSError as exc:
            QMessageBox.warning(self, "Carpeta no disponible", str(exc))

    def _current_audio_output_dir(self) -> Path:
        if self.project:
            saved = self.project.get("audio_output_dir")
            if saved:
                return Path(saved)
        return Path(self.settings.get("audio_output_dir", DEFAULT_AUDIO_OUTPUT))

    def _update_output_dir_display(self):
        output_dir = self._current_audio_output_dir()
        self.output_dir_display.setText(str(output_dir))
        self.output_dir_display.setToolTip(str(output_dir))

    def open_audio_output_folder(self):
        output_dir = self._current_audio_output_dir()
        output_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(output_dir))
        except OSError as exc:
            QMessageBox.warning(self, "No se pudo abrir la carpeta", str(exc))

    def add_profile(self):
        dialog = ProfileDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        profile = {
            "id": str(uuid.uuid4()),
            "name": dialog.name_edit.text().strip(),
            "mode": "voice_design",
            "description": dialog.description_edit.toPlainText().strip(),
            "created_at": utc_now(),
        }
        self.store.save_profile(profile)
        self._load_profiles(profile["id"])

    def edit_profile(self):
        profile = self.selected_profile()
        if not profile:
            return
        if profile.get("mode") == "voice_clone":
            dialog = VoiceCloneProfileDialog(
                profile["name"],
                profile.get("reference_audio_path", ""),
                profile.get("reference_text", ""),
                self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                self._save_clone_profile(profile["id"], dialog, profile.get("created_at", utc_now()))
            except Exception as exc:
                QMessageBox.warning(self, "No se pudo guardar la muestra", str(exc))
                return
            finally:
                dialog.cleanup_capture()
            self._load_profiles(profile["id"])
            return
        dialog = ProfileDialog(profile["name"], profile["description"], self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        profile["name"] = dialog.name_edit.text().strip()
        profile["description"] = dialog.description_edit.toPlainText().strip()
        self.store.save_profile(profile)
        self._load_profiles(profile["id"])

    def _save_clone_profile(self, profile_id: str, dialog: VoiceCloneProfileDialog, created_at: str) -> dict:
        source = Path(dialog.audio_path_edit.text().strip())
        audio, duration = normalize_reference_audio(source)
        audio_hash = hashlib.sha256(audio).hexdigest()
        folder = self.store.root / "Config" / "VoiceProfiles" / profile_id
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / f"reference-{audio_hash[:12]}.wav"
        if not destination.exists():
            temporary = destination.with_suffix(".wav.part")
            temporary.write_bytes(audio)
            temporary.replace(destination)
        profile = {
            "id": profile_id,
            "name": dialog.name_edit.text().strip(),
            "mode": "voice_clone",
            "reference_audio_path": str(destination),
            "reference_text": dialog.reference_text_edit.toPlainText().strip(),
            "reference_duration_seconds": duration,
            "reference_audio_sha256": audio_hash,
            "created_at": created_at,
        }
        self.store.save_profile(profile)
        return profile

    def add_clone_profile(self):
        dialog = VoiceCloneProfileDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        profile_id = str(uuid.uuid4())
        try:
            self._save_clone_profile(profile_id, dialog, utc_now())
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo crear el perfil clonado", str(exc))
            return
        finally:
            dialog.cleanup_capture()
        self._load_profiles(profile_id)

    def _on_mode_changed(self, *_):
        self.book_chapters_panel.setVisible(self.mode_combo.currentData() == "book")

    def add_book_chapters(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Seleccionar capítulos del libro",
            "",
            "Capítulos de texto (*.txt);;Todos los archivos (*.*)",
        )
        if not paths:
            return
        known = {str(Path(path).resolve()).casefold() for path in self.book_chapters}
        for path in paths:
            normalized = str(Path(path).resolve())
            if normalized.casefold() in known:
                continue
            known.add(normalized.casefold())
            self.book_chapters.append(normalized)
            self.book_chapters_list.addItem(Path(normalized).name)
            self.book_chapters_list.item(self.book_chapters_list.count() - 1).setData(Qt.ItemDataRole.UserRole, normalized)
        if self.book_chapters_list.currentRow() < 0 and self.book_chapters_list.count():
            self.book_chapters_list.setCurrentRow(0)
        self.statusBar().showMessage(f"{self.book_chapters_list.count()} capítulos en el libro", 5000)

    def select_book_chapter(self, item, _previous=None):
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        try:
            text = extract_document_text(path)
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo cargar el capítulo", f"{Path(path).name}: {exc}")
            return
        self.chapter_edit.setText(Path(path).stem)
        self.text_edit.setPlainText(text)
        self.statusBar().showMessage(f"Capítulo seleccionado · {Path(path).name}", 5000)

    def open_txt(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Importar texto desde archivo",
            "",
            "Documentos compatibles (*.txt *.md *.markdown *.csv *.log *.pdf *.docx *.epub *.odt *.html *.htm *.xhtml *.rtf);;Todos los archivos (*.*)",
        )
        if not path:
            return
        try:
            text = extract_document_text(path)
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo importar el archivo", str(exc))
            return
        self.text_edit.setPlainText(text)
        if not self.work_edit.text().strip():
            self.work_edit.setText(Path(path).stem)
        self.statusBar().showMessage(f"Texto importado desde {Path(path).name}", 5000)

    def _current_editor_values(self):
        work = self.work_edit.text().strip()
        chapter = self.chapter_edit.text().strip()
        text = self.text_edit.toPlainText()
        profile = self.selected_profile()
        if not work or not chapter:
            raise ValueError("Escribe el nombre de la obra y del capítulo.")
        if not text.strip():
            raise ValueError("Escribe o carga el texto del capítulo.")
        if not profile:
            raise ValueError("Crea o selecciona un perfil de voz.")
        return work, chapter, text, profile

    def _new_project(self, work: str, chapter: str, text: str, profile: dict) -> dict:
        project = self.store.new_project(
            work,
            chapter,
            text,
            profile,
            audio_output_dir=str(self.settings.get("audio_output_dir", DEFAULT_AUDIO_OUTPUT)),
        )
        self.project = project
        self.store.save_project(project)
        self._refresh_recent_projects()
        self._dirty = False
        self._update_audio_details()
        self._update_output_dir_display()
        return project

    def save_project(self):
        try:
            work, chapter, text, profile = self._current_editor_values()
            if self.project is None:
                self._new_project(work, chapter, text, profile)
            else:
                old_text = self.project.get("original_text", "")
                old_profile = profile_snapshot(self.project.get("voice_profile", profile))
                new_profile = profile_snapshot(profile)
                voice_changed = old_profile != new_profile
                has_masters = any(s.get("status") == "completed" for s in self.project.get("segments", []))
                if (text != old_text or voice_changed) and has_masters:
                    self._new_project(work, chapter, text, profile)
                    QMessageBox.information(
                        self,
                        "Nueva versión de proyecto",
                        "Se creó una nueva versión para conservar los WAV maestros anteriores y aplicar el nuevo texto o perfil de voz.",
                    )
                else:
                    if text != old_text or voice_changed:
                        self.project["segments"] = []
                    self.project.update(
                        {
                            "project_name": f"{work} — {chapter}",
                            "work_name": work,
                            "chapter_name": chapter,
                            "original_text": text,
                            "voice_profile": profile_snapshot(profile),
                            "audio_output_dir": str(self._current_audio_output_dir()),
                        }
                    )
                    self.store.save_project(self.project)
            self._dirty = False
            self._refresh_recent_projects()
            self._refresh_segments()
            self._update_output_dir_display()
            self.statusBar().showMessage("Proyecto guardado en el almacenamiento local", 4000)
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo guardar el proyecto", str(exc))

    def split_text(self):
        try:
            work, chapter, text, profile = self._current_editor_values()
        except Exception as exc:
            QMessageBox.information(self, "Falta información", str(exc))
            return
        if self.project and self.project.get("segments"):
            has_output = any(segment.get("status") == "completed" for segment in self.project["segments"])
            if has_output:
                answer = QMessageBox.question(
                    self,
                    "Conservar los WAV anteriores",
                    "Dividir de nuevo creará una nueva versión del proyecto y conservará los audios ya generados. ¿Continuar?",
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                self._new_project(work, chapter, text, profile)
            elif self.project.get("original_text") != text:
                self.project["segments"] = []
                self.project["original_text"] = text
                self.store.save_project(self.project)
        if self.project is None:
            self._new_project(work, chapter, text, profile)
        self.save_project()
        if not self.project or self._dirty:
            return
        self.split_button.setEnabled(False)
        self.text_edit.setEnabled(False)
        self.target_tokens.setEnabled(False)
        self.profile_combo.setEnabled(False)
        self.statusBar().showMessage("Contando tokens con el tokenizer del servidor…")
        self.segment_worker = SegmentWorker(
            self.host_edit.text(),
            self.port_edit.value(),
            text,
            profile,
            self.target_tokens.value(),
        )
        self.segment_worker.completed.connect(self._segments_ready)
        self.segment_worker.failed.connect(self._segment_failed)
        self.segment_worker.finished.connect(self._segment_thread_finished)
        self.segment_worker.start()

    def _segment_thread_finished(self):
        if self._book_queue_active and self._book_queue_waiting_for_segment_finish:
            self._book_queue_waiting_for_segment_finish = False
            self.start_generation()
            return
        if not self._book_queue_active:
            self.split_button.setEnabled(True)
            self.text_edit.setEnabled(True)
            self.target_tokens.setEnabled(True)
            self.profile_combo.setEnabled(True)

    def _segments_ready(self, pieces):
        if not self.project:
            return
        self.project["original_text"] = self.text_edit.toPlainText()
        self.project["voice_profile"] = profile_snapshot(self.selected_profile())
        self.project["segments"] = [
            {
                "id": str(uuid.uuid4()),
                "number": i + 1,
                "text": piece,
                "token_count": count,
                "status": "pending",
                "audio_path": None,
                "server_job_id": None,
                "idempotency_key": None,
                "error": None,
            }
            for i, (piece, count) in enumerate(pieces)
        ]
        self.store.save_project(self.project)
        self._refresh_segments()
        self._dirty = False
        self.statusBar().showMessage(f"Texto dividido en {len(pieces)} fragmentos según los tokens reales del modelo.", 7000)

    def _segment_failed(self, message: str):
        if self._book_queue_active:
            self._mark_book_queue_item("Error")
            self._book_queue_active = False
            self._set_generation_controls(False)
        self.statusBar().showMessage("No se pudo dividir el texto", 5000)
        QMessageBox.warning(self, "Error de segmentación", message)

    def _refresh_segments(self):
        segments = self.project.get("segments", []) if self.project else []
        selected_row = self.segment_table.currentRow()
        self.segment_table.blockSignals(True)
        self.segment_table.setRowCount(len(segments))
        status_names = {"pending": "Pendiente", "processing": "En proceso", "completed": "Completado", "error": "Error", "cancelled": "Cancelado"}
        status_colors = {
            "pending": QColor("#f1f4f6"),
            "processing": QColor("#fff1cc"),
            "completed": QColor("#e2f3ed"),
            "error": QColor("#fde8e6"),
            "cancelled": QColor("#eee9f5"),
        }
        for row, segment in enumerate(segments):
            state = segment.get("status", "pending")
            values = [f"Fragmento {row + 1:02d}", f"{segment.get('token_count', '')}", status_names.get(state, state)]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setBackground(status_colors.get(state, QColor("white")))
                item.setToolTip(segment.get("text", ""))
                self.segment_table.setItem(row, column, item)
            self.segment_table.setRowHeight(row, 38)
        if segments:
            selected_row = min(max(selected_row, 0), len(segments) - 1)
            self.segment_table.selectRow(selected_row)
        self.segment_table.blockSignals(False)
        self._show_segment_preview(selected_row)
        completed = sum(segment.get("status") == "completed" for segment in segments)
        self.progress_bar.setValue(int(100 * completed / len(segments)) if segments else 0)
        self.generation_count.setText(f"{completed} / {len(segments)}")
        if not segments:
            self.generation_status.setText("Listo para generar")
        elif any(segment.get("status") == "error" for segment in segments):
            self.generation_status.setText("Hay fragmentos con error; selecciónalos para reintentarlos")
        elif completed == len(segments):
            self.generation_status.setText("Generación completada")
        else:
            self.generation_status.setText("Listo para continuar la cola")
        if not segments:
            summary = "Aún no has dividido el texto"
        else:
            pending = sum(segment.get("status") == "pending" for segment in segments)
            errors = sum(segment.get("status") == "error" for segment in segments)
            word = "fragmento" if len(segments) == 1 else "fragmentos"
            summary = f"{len(segments)} {word} · {completed} listos · {pending} pendientes"
            if errors:
                summary += f" · {errors} con error"
        self.segment_summary.setText(summary)
        self._update_audio_details()

    def _update_audio_details(self):
        project = self.project
        if not project:
            self.audio_info.setText("Completa la síntesis para revisar el audio del capítulo.")
            self.audio_wav_label.setText("WAV maestro: todavía no creado")
            self.audio_mp3_label.setText("Exportación MP3: todavía no creada")
            self.audio_output_label.setText(str(self._current_audio_output_dir()))
            return
        segments = project.get("segments", [])
        completed = sum(segment.get("status") == "completed" for segment in segments)
        self.audio_info.setText(
            f"{project.get('work_name', '')} · {project.get('chapter_name', '')} · "
            f"{completed} de {len(segments)} fragmentos sintetizados"
        )
        wav_path = project.get("chapter_wav")
        mp3_path = project.get("chapter_mp3")
        self.audio_wav_label.setText(f"WAV maestro: {wav_path or 'todavía no creado'}")
        bitrate = project.get("mp3_bitrate_kbps")
        mp3_suffix = f" · {bitrate} kb/s" if mp3_path and bitrate else ""
        self.audio_mp3_label.setText(f"Exportación MP3: {mp3_path or 'todavía no creada'}{mp3_suffix}")
        self.audio_output_label.setText(str(self._current_audio_output_dir()))

    def _show_segment_preview(self, row: int, *_):
        segments = self.project.get("segments", []) if self.project else []
        if not (0 <= row < len(segments)):
            self.segment_preview.clear()
            self.segment_preview_title.setText("Vista previa del fragmento")
            self.edit_segment_button.setEnabled(False)
            return
        segment = segments[row]
        self.segment_preview.setPlainText(segment.get("text", ""))
        self.segment_preview_title.setText(
            f"Fragmento {row + 1} de {len(segments)} · {segment.get('token_count', 0)} tokens"
        )
        self.edit_segment_button.setEnabled(True)

    def edit_segment(self):
        if not self.project:
            return
        row = self.segment_table.currentRow()
        segments = self.project.get("segments", [])
        if row < 0 or row >= len(segments):
            return
        segment = segments[row]
        dialog = FragmentDialog(segment.get("text", ""), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        text = dialog.editor.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "Fragmento vacío", "El fragmento debe tener texto.")
            return
        try:
            client = QwenApiClient(self._server_address(), timeout=20)
            count = client.count_tokens([text], self.project["voice_profile"])[0]
            safe_limit = int(self.capabilities.get("safe_input_tokens") or 24576)
            if count > safe_limit:
                raise ValueError(f"El fragmento tiene {count} tokens y excede el límite seguro de {safe_limit}.")
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo validar el fragmento", str(exc))
            return
        segment.update(
            {
                "id": str(uuid.uuid4()),
                "text": text,
                "token_count": count,
                "status": "pending",
                "audio_path": None,
                "server_job_id": None,
                "idempotency_key": None,
                "error": None,
            }
        )
        self.store.save_project(self.project)
        self._refresh_segments()

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir proyecto", str(self.store.root / "Projects"), "Proyecto Qwen Audio (*.json)")
        if not path:
            return
        try:
            project = self.store.load_project(Path(path))
            self._display_project(project)
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            QMessageBox.warning(self, "No se pudo abrir el proyecto", str(exc))

    def _display_project(self, project: dict):
        self.project = project
        self.project.setdefault("audio_output_dir", self.settings.get("audio_output_dir", str(DEFAULT_AUDIO_OUTPUT)))
        self.work_edit.setText(project.get("work_name", ""))
        self.chapter_edit.setText(project.get("chapter_name", ""))
        self.text_edit.setPlainText(project.get("original_text", ""))
        profile_id = project.get("voice_profile", {}).get("id")
        if self.profile_combo.findData(profile_id) < 0:
            archived_profile = dict(project.get("voice_profile", {}))
            archived_profile.setdefault("name", "Perfil archivado")
            self.profiles.append(archived_profile)
            label = archived_profile["name"] + (" · clonada" if archived_profile.get("mode") == "voice_clone" else "")
            self.profile_combo.addItem(label, profile_id)
        self.profile_combo.setCurrentIndex(max(0, self.profile_combo.findData(profile_id)))
        self._on_profile_changed()
        self._refresh_segments()
        self._update_audio_details()
        self._update_output_dir_display()
        self._dirty = False
        self.statusBar().showMessage(f"Proyecto recuperado · {project.get('project_name', '')}")

    def _refresh_recent_projects(self):
        self.recent_projects = self.store.find_projects()

    def start_generation(self):
        if not self._book_queue_active and self.mode_combo.currentData() == "book" and self.book_chapters:
            self._start_book_queue()
            return
        if not self.project:
            self.save_project()
        if not self.project:
            return
        if self._dirty:
            self.save_project()
        if self._dirty or not self.project.get("segments"):
            QMessageBox.information(self, "Prepara los fragmentos", "Guarda el proyecto y divide el texto antes de generar.")
            return
        if self.worker and self.worker.isRunning():
            return
        try:
            self.worker = GenerationWorker(DEFAULT_ROOT, self.project, self.host_edit.text(), self.port_edit.value())
            self.worker.progress.connect(self._generation_progress)
            self.worker.completed.connect(self._generation_completed)
            self.worker.failed.connect(self._generation_failed)
            self.worker.finished.connect(self._generation_thread_finished)
            self._set_generation_controls(True)
            self.statusBar().showMessage("Iniciando la cola en orden…")
            self.worker.start()
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo iniciar la cola", str(exc))

    def _set_generation_controls(self, active: bool):
        for widget in (
            self.generate_button, self.retry_button, self.split_button, self.edit_segment_button,
            self.mode_combo, self.add_book_chapters_button, self.book_chapters_list,
            self.work_edit, self.chapter_edit, self.text_edit, self.profile_combo,
            self.target_tokens, self.output_dir_button,
        ):
            widget.setEnabled(not active)
        self.stop_button.setEnabled(active)

    def _start_book_queue(self):
        if self.worker and self.worker.isRunning():
            return
        if self.segment_worker and self.segment_worker.isRunning():
            return
        work = self.work_edit.text().strip()
        profile = self.selected_profile()
        if not work or not profile:
            QMessageBox.information(self, "Falta información", "Indica el nombre de la obra y selecciona un perfil de voz antes de iniciar el libro.")
            return
        if not self.book_chapters:
            QMessageBox.information(self, "Libro vacío", "Selecciona los archivos TXT que quieres narrar.")
            return
        self._book_queue_paths = list(self.book_chapters)
        for index, path in enumerate(self._book_queue_paths):
            self.book_chapters_list.item(index).setText(Path(path).name)
        self._book_queue_index = 0
        self._book_queue_work = work
        self._book_queue_profile = profile_snapshot(profile)
        self._book_queue_active = True
        self._book_queue_advance_pending = False
        self._book_queue_stop_requested = False
        self._set_generation_controls(True)
        self._prepare_book_queue_chapter()

    def _mark_book_queue_item(self, status: str):
        if 0 <= self._book_queue_index < self.book_chapters_list.count():
            item = self.book_chapters_list.item(self._book_queue_index)
            item.setText(f"{status} · {Path(self._book_queue_paths[self._book_queue_index]).name}")

    def _prepare_book_queue_chapter(self):
        if not self._book_queue_active:
            return
        if self._book_queue_index >= len(self._book_queue_paths):
            self._book_queue_active = False
            self._set_generation_controls(False)
            self.generation_status.setText("Libro completado")
            self.statusBar().showMessage("Todos los capítulos del libro han sido sintetizados.", 10000)
            return
        path = self._book_queue_paths[self._book_queue_index]
        try:
            text = extract_document_text(path)
            if not text.strip():
                raise ValueError("El archivo no contiene texto.")
            chapter = Path(path).stem
            self._mark_book_queue_item("En proceso")
            self.chapter_edit.setText(chapter)
            self.work_edit.setText(self._book_queue_work)
            self.text_edit.setPlainText(text)
            self.project = None
            self._new_project(self._book_queue_work, chapter, text, self._book_queue_profile)
            self._book_queue_waiting_for_segment_finish = True
            self.statusBar().showMessage(f"Preparando capítulo {self._book_queue_index + 1} de {len(self._book_queue_paths)} · {chapter}")
            self.split_text()
        except Exception as exc:
            self._mark_book_queue_item("Error")
            self._book_queue_active = False
            self._set_generation_controls(False)
            QMessageBox.warning(self, "No se pudo preparar el capítulo", f"{Path(path).name}: {exc}")

    def _advance_book_queue(self):
        if not self._book_queue_active or not self._book_queue_advance_pending:
            return
        self._book_queue_advance_pending = False
        self._book_queue_index += 1
        self._prepare_book_queue_chapter()

    def stop_after_current(self):
        if self.worker and self.worker.isRunning():
            if self._book_queue_active:
                self._book_queue_stop_requested = True
            self.worker.request_stop()
            self.stop_button.setText("Esperando al fragmento…")
            self.stop_button.setEnabled(False)
            self.statusBar().showMessage("El modelo terminará el fragmento actual; no admite cancelación segura durante la inferencia.")

    def _generation_progress(self, project, complete: int, total: int, message: str):
        self.project = project
        self._refresh_segments()
        self.progress_bar.setValue(int(100 * complete / total) if total else 0)
        self.generation_count.setText(f"{complete} / {total}")
        self.generation_status.setText(message)
        self.statusBar().showMessage(message)

    def _generation_completed(self, project, message: str):
        self.project = project
        self._refresh_segments()
        self.generation_status.setText(message)
        self.statusBar().showMessage(message, 7000)
        if self._book_queue_active:
            all_done = bool(project.get("segments")) and all(s.get("status") == "completed" for s in project["segments"])
            if all_done and not self._book_queue_stop_requested:
                try:
                    paths = [Path(segment["audio_path"]) for segment in project["segments"]]
                    if any(not path.is_file() for path in paths):
                        raise FileNotFoundError("No se encontró uno de los WAV de los fragmentos.")
                    wav_path = self.store.chapter_wav_path(project)
                    duration = join_wav_files(paths, wav_path)
                    project["chapter_wav"] = str(wav_path)
                    project["chapter_wav_created_at"] = utc_now()

                    mp3_path = self.store.chapter_mp3_path(project)
                    mp3_bitrate = 192
                    export_mp3(wav_path, mp3_path, mp3_bitrate)
                    project["chapter_mp3"] = str(mp3_path)
                    project["mp3_bitrate_kbps"] = mp3_bitrate
                    project["chapter_mp3_created_at"] = utc_now()
                    self.store.save_project(project)
                    self._refresh_segments()
                    self._update_audio_details()
                    self._mark_book_queue_item("Completado")
                    self.statusBar().showMessage(
                        f"Capítulo completado · WAV maestro y MP3 listos · {duration / 60:.1f} min",
                        10000,
                    )
                    self._book_queue_advance_pending = True
                except Exception as exc:
                    self._mark_book_queue_item("Error al exportar")
                    self._book_queue_active = False
                    self._book_queue_advance_pending = False
                    self._set_generation_controls(False)
                    self.statusBar().showMessage("La cola se detuvo: no se pudieron crear los archivos maestros.")
                    QMessageBox.warning(
                        self,
                        "No se pudieron crear los archivos del capítulo",
                        f"El capítulo se sintetizó, pero falló la creación del WAV maestro o del MP3.\n\n{exc}",
                    )
            else:
                self._mark_book_queue_item("Detenido")
                self._book_queue_active = False
                self._set_generation_controls(False)

    def _generation_failed(self, project, message: str):
        self.project = project
        self._refresh_segments()
        if self._book_queue_active:
            self._mark_book_queue_item("Error")
            self._book_queue_active = False
            self._book_queue_advance_pending = False
            self._set_generation_controls(False)
        self.generation_status.setText("La cola se detuvo ante un error")
        self.statusBar().showMessage("La cola se detuvo ante un error.")
        QMessageBox.warning(self, "Generación detenida", message)

    def _generation_thread_finished(self):
        if self.worker:
            self.worker.deleteLater()
            self.worker = None
        self.stop_button.setText("Detener tras el actual")
        if self._book_queue_active and self._book_queue_advance_pending:
            self._advance_book_queue()
            return
        if not self._book_queue_active:
            self._set_generation_controls(False)
            self.stop_button.setEnabled(False)

    def retry_selected(self):
        if not self.project:
            return
        row = self.segment_table.currentRow()
        segments = self.project.get("segments", [])
        if row < 0 or row >= len(segments) or segments[row].get("status") != "error":
            QMessageBox.information(self, "Selecciona un error", "Selecciona un fragmento con error para reintentarlo.")
            return
        segments[row].update(
            {
                "status": "pending",
                "idempotency_key": None,
                "server_job_id": None,
                "server_state": None,
                "error": None,
            }
        )
        self.store.save_project(self.project)
        self._refresh_segments()
        self.start_generation()

    def _selected_audio_path(self) -> Path | None:
        if not self.project:
            return None
        row = self.segment_table.currentRow()
        if 0 <= row < len(self.project.get("segments", [])):
            path = self.project["segments"][row].get("audio_path")
            if path and Path(path).exists():
                return Path(path)
        chapter = self.project.get("chapter_wav")
        if chapter and Path(chapter).exists():
            return Path(chapter)
        return None

    def play_selected(self):
        path = self._selected_audio_path()
        if not path:
            QMessageBox.information(self, "Audio no disponible", "Selecciona un fragmento completado o une el capítulo primero.")
            return
        try:
            os.startfile(str(path))
            self.statusBar().showMessage(f"Abierto en el reproductor de Windows · {path.name}", 5000)
        except OSError as exc:
            QMessageBox.warning(self, "No se pudo reproducir el audio", str(exc))

    def join_chapter(self):
        if not self.project or not self.project.get("segments"):
            return
        if any(segment.get("status") != "completed" for segment in self.project["segments"]):
            QMessageBox.information(self, "Faltan fragmentos", "Completa todos los fragmentos antes de unir el capítulo.")
            return
        paths = [Path(segment["audio_path"]) for segment in self.project["segments"]]
        if any(not path.exists() for path in paths):
            QMessageBox.warning(self, "Falta un WAV", "No se encontró uno de los WAV maestros.")
            return
        destination = self.store.chapter_wav_path(self.project)
        try:
            duration = join_wav_files(paths, destination)
            self.project["chapter_wav"] = str(destination)
            self.project["chapter_wav_created_at"] = utc_now()
            self.store.save_project(self.project)
            self._update_audio_details()
            self.statusBar().showMessage(f"Capítulo unido sin modificar muestras · {duration / 60:.1f} min", 7000)
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo unir el capítulo", str(exc))

    def export_chapter_mp3(self):
        if not self.project or not self.project.get("chapter_wav"):
            QMessageBox.information(self, "Une el capítulo primero", "Genera el capítulo WAV antes de exportar MP3.")
            return
        bitrate, ok = QInputDialog.getInt(self, "Calidad MP3", "Bitrate (kb/s)", 192, 96, 320, 32)
        if not ok:
            return
        destination = self.store.chapter_mp3_path(self.project)
        try:
            export_mp3(Path(self.project["chapter_wav"]), destination, bitrate)
            self.project["chapter_mp3"] = str(destination)
            self.project["mp3_bitrate_kbps"] = bitrate
            self.project["chapter_mp3_created_at"] = utc_now()
            self.store.save_project(self.project)
            self._update_audio_details()
            self.statusBar().showMessage(f"MP3 exportado · {destination}", 7000)
        except Exception as exc:
            QMessageBox.warning(self, "No se pudo exportar MP3", str(exc))

    def open_full_synthesis(self):
        profiles = self.store.load_profiles()
        output_dir = self.settings.get("audio_output_dir", str(DEFAULT_AUDIO_OUTPUT))
        dialog = FullSynthesisDialog(
            self.host_edit.text().strip(),
            self.port_edit.value(),
            profiles,
            output_dir,
            self,
        )
        dialog.exec()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            answer = QMessageBox.question(
                self,
                "Generación en curso",
                "El fragmento que está sintetizándose no se puede cancelar. ¿Detener la cola al terminarlo y esperar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.worker.request_stop()
            self.worker.wait()
        if self._dirty:
            answer = QMessageBox.question(
                self,
                "Cambios sin guardar",
                "Hay cambios de texto. ¿Guardarlos antes de cerrar?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Save:
                self.save_project()
                if self._dirty:
                    event.ignore()
                    return
        event.accept()

