from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from qwen_audio_studio.window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Qwen Audio Studio")
    app.setOrganizationName("Qwen Audio Studio")
    try:
        window = MainWindow()
    except Exception as exc:
        QMessageBox.critical(
            None,
            "No se pudo iniciar Qwen Audio Studio",
            f"No se pudo preparar el almacenamiento local de la aplicación.\n\n{exc}",
        )
        return
    window.show()
    sys.exit(app.exec())
