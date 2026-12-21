from PySide6.QtCore import QThread, Signal

from qwen_audio_studio.api_client import QwenApiClient, ServerAddress
from qwen_audio_studio.text_splitter import split_with_token_limit


class SegmentWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, host: str, port: int, text: str, voice_profile: dict, target_tokens: int):
        super().__init__()
        self.host, self.port = host, port
        self.text, self.voice_profile = text, voice_profile
        self.target_tokens = target_tokens

    def run(self) -> None:
        try:
            client = QwenApiClient(ServerAddress(self.host, self.port), timeout=20)
            pieces = split_with_token_limit(
                self.text,
                self.target_tokens,
                lambda batch: client.count_tokens(batch, self.voice_profile),
            )
            self.completed.emit(pieces)
        except Exception as exc:
            self.failed.emit(str(exc))
