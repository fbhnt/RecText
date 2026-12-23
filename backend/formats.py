from __future__ import annotations

import json
import re
from typing import Any

from .config import format_lang_label


def _ms_to_hms(ms: int, sep: str = ",", include_hours: bool = True) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    if include_hours or hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def _ms_to_short(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _clean_spacing(text: str) -> str:
    # Ensure a space after English punctuation followed immediately by an ASCII letter
    return re.sub(r"([.,!?])\s*([a-zA-Z])", r"\1 \2", text).strip()


def format_plain_txt(
    result: dict[str, Any],
    paragraph_mode: str = "gap",
    paragraph_gap_s: float = 1.2,
    include_lang_tag: bool = False,
) -> str:
    sentences = result.get("sentences") or []
    if not sentences:
        return _clean_spacing(result.get("text") or "")

    def _sent_text(s: dict[str, Any]) -> str:
        t = (s.get("text") or "").strip()
        if include_lang_tag and s.get("lang"):
            return f"[{format_lang_label(s['lang'])}] {t}"
        return t

    if paragraph_mode == "newline":
        return "\n".join(_sent_text(s) for s in sentences if (s.get("text") or "").strip())

    if paragraph_mode == "single":
        if include_lang_tag:
            return " ".join(_sent_text(s) for s in sentences if (s.get("text") or "").strip())
        return _clean_spacing("".join((s.get("text") or "") for s in sentences))

    # "gap": start a new paragraph whenever silence gap >= threshold
    gap_ms = max(0, int(paragraph_gap_s * 1000))
    paragraphs: list[str] = []
    current_parts: list[str] = []
    prev_end: int | None = None

    for s in sentences:
        t = (s.get("text") or "").strip()
        if not t:
            continue
        start_ms = int(s.get("start_ms", 0))
        end_ms = int(s.get("end_ms", start_ms))
        if prev_end is not None and (start_ms - prev_end) >= gap_ms and current_parts:
            paragraphs.append(_clean_spacing("".join(current_parts)))
            current_parts = []
        prefix = f"[{format_lang_label(s['lang'])}] " if include_lang_tag and s.get("lang") else ""
        current_parts.append(prefix + t)
        prev_end = end_ms

    if current_parts:
        paragraphs.append(_clean_spacing("".join(current_parts)))

    return "\n\n".join(paragraphs)


def format_timestamped_txt(
    result: dict[str, Any],
    include_lang_tag: bool = False,
) -> str:
    sentences = result.get("sentences") or []
    if not sentences:
        return _clean_spacing(result.get("text") or "")
    lines = []
    for s in sentences:
        t = (s.get("text") or "").strip()
        if not t:
            continue
        start = _ms_to_short(s.get("start_ms", 0))
        end = _ms_to_short(s.get("end_ms", 0))
        lang_part = ""
        if include_lang_tag and s.get("lang"):
            lang_part = f" [{format_lang_label(s['lang'])}]"
        lines.append(f"[{start} - {end}]{lang_part} {t}")
    return "\n".join(lines)


def format_srt(result: dict[str, Any]) -> str:
    sentences = result.get("sentences") or []
    blocks = []
    idx = 1
    for s in sentences:
        t = (s.get("text") or "").strip()
        if not t:
            continue
        start = _ms_to_hms(s.get("start_ms", 0), sep=",", include_hours=True)
        end = _ms_to_hms(s.get("end_ms", 0), sep=",", include_hours=True)
        blocks.append(f"{idx}\n{start} --> {end}\n{t}")
        idx += 1
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def format_vtt(result: dict[str, Any]) -> str:
    sentences = result.get("sentences") or []
    blocks = ["WEBVTT"]
    for s in sentences:
        t = (s.get("text") or "").strip()
        if not t:
            continue
        start = _ms_to_hms(s.get("start_ms", 0), sep=".", include_hours=True)
        end = _ms_to_hms(s.get("end_ms", 0), sep=".", include_hours=True)
        blocks.append(f"{start} --> {end}\n{t}")
    return "\n\n".join(blocks) + "\n"


def format_json(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def export_content(
    result: dict[str, Any],
    fmt: str,
    settings: dict[str, Any] | None = None,
    override_text: str | None = None,
) -> tuple[str, str, str]:
    """Return (content, extension, mime_type)."""
    settings = settings or {}
    fmt = fmt.lower()
    if fmt == "txt":
        if override_text is not None:
            return override_text, ".txt", "text/plain; charset=utf-8"
        text = format_plain_txt(
            result,
            paragraph_mode=settings.get("txt_paragraph_mode", "gap"),
            paragraph_gap_s=float(settings.get("txt_paragraph_gap_s", 1.2)),
            include_lang_tag=bool(settings.get("txt_include_lang_tag", False)),
        )
        return text, ".txt", "text/plain; charset=utf-8"
    if fmt == "txt_ts":
        text = format_timestamped_txt(
            result,
            include_lang_tag=bool(settings.get("txt_include_lang_tag", False)),
        )
        return text, ".timestamp.txt", "text/plain; charset=utf-8"
    if fmt == "srt":
        return format_srt(result), ".srt", "application/x-subrip; charset=utf-8"
    if fmt == "vtt":
        return format_vtt(result), ".vtt", "text/vtt; charset=utf-8"
    if fmt == "json":
        return format_json(result), ".json", "application/json; charset=utf-8"
    raise ValueError(f"不支持的导出格式: {fmt}")
