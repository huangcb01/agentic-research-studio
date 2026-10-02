"""音频入库：faster-whisper 本地转写（P1，可选依赖 --extra local）。

时间戳保留在 segment.locator {start, end}；转写内容会生成笔记草稿，
由人工过目后修改（meta.transcribed 标记 + 事件提醒）。
"""

from __future__ import annotations

from app.config import settings

from .base import ParseResult, Segment

_AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".webm", ".mp4")
_MODEL_CACHE: dict = {}


def is_audio(filename: str) -> bool:
    return filename.lower().endswith(_AUDIO_EXT)


def _get_model():
    """进程级模型缓存：按 whisper_model 键复用，避免每次转写重新加载。"""
    key = settings.whisper_model or "base"
    if key not in _MODEL_CACHE:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise RuntimeError("音频入库需要本地模型依赖：uv sync --extra local（faster-whisper）") from e
        _MODEL_CACHE[key] = WhisperModel(key, device="cpu", compute_type="int8")
    return _MODEL_CACHE[key]


def transcribe(data: bytes) -> list[Segment]:
    import io

    model = _get_model()

    segments: list[Segment] = []
    seg_iter, _info = model.transcribe(io.BytesIO(data), vad_filter=True)
    for s in seg_iter:
        text = s.text.strip()
        if not text:
            continue
        segments.append(Segment(
            kind="transcript", text=text,
            heading_path=f"t.{int(s.start)}s",
            locator={"start": round(s.start, 1), "end": round(s.end, 1)},
        ))
    return segments


def parse_audio(data: bytes, filename: str) -> ParseResult:
    segments = transcribe(data)
    title = filename.rsplit(".", 1)[0] if "." in filename else filename
    if not segments:
        # 无法转写（静音/过短/依赖缺失之外的错误）→ 空笔记材料
        return ParseResult(title=title, authors="", segments=[], meta={"transcribed": True, "note": "no speech detected"})
    return ParseResult(title=title, authors="", segments=segments,
                       meta={"transcribed": True, "note": "转写草稿，请人工过目"})
