from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FIRERED_REPO_DIR = BASE_DIR / "FireRedASR2S"
MODELS_DIR = BASE_DIR / "pretrained_models"
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
CACHE_DIR = DATA_DIR / "cache"
OUTPUTS_DIR = DATA_DIR / "outputs"
DB_PATH = DATA_DIR / "jobs.json"
SETTINGS_PATH = DATA_DIR / "settings.json"

for _d in (DATA_DIR, UPLOADS_DIR, CACHE_DIR, OUTPUTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v",
    ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp", ".rmvb",
}
AUDIO_EXTS = {
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma",
    ".amr", ".ape", ".aiff", ".ac3", ".mka",
}
SUPPORTED_EXTS = VIDEO_EXTS | AUDIO_EXTS

DEFAULT_SETTINGS = {
    # Engine settings
    "models_dir": "",
    "onnx_decoder_mode": "aed",      # aed | ctc
    "use_half": True,
    "enable_vad": True,
    "enable_lid": True,
    "enable_punc": True,
    "return_timestamp": True,
    "asr_batch_size": 8,
    "punc_batch_size": 16,
    "beam_size": 3,
    "vad_speech_threshold": 0.4,
    "vad_max_speech_s": 20.0,
    "vad_min_silence_s": 0.2,
    # Formatting & export settings
    "default_export_format": "txt",  # txt | txt_ts | srt | vtt | json
    "txt_paragraph_mode": "gap",     # single | newline | gap
    "txt_paragraph_gap_s": 1.2,
    "txt_include_lang_tag": False,
    "auto_save_next_to_source": False,
    "auto_save_dir": "",
    "auto_save_formats": ["txt"],
    "merge_use_folder_name": True,
    "merge_export_dir": "",
    "clear_exported_jobs": False,
    # App settings
    "auto_load_model": True,
    "ui_engine_expanded": False,
    "ui_txt_expanded": False,
    "ui_merge_expanded": False,
    "ui_batch_expanded": False,
    "ui_settings_scroll_y": 0,
}

# Friendly Chinese labels for FireRedLID codes
LANG_LABELS = {
    "zh mandarin": "普通话",
    "zh": "中文",
    "zh yue": "粤语",
    "zh xinan": "西南官话",
    "zh north": "北方官话",
    "zh min": "闽语",
    "zh other": "其他汉语方言",
    "bo": "藏语",
    "zh cantonese": "粤语",
    "zh sichuan": "四川话",
    "zh shanghai": "上海话",
    "zh wu": "吴语",
    "zh minnan": "闽南语",
    "zh hakka": "客家话",
    "zh xiang": "湘语",
    "zh gan": "赣语",
    "zh northeast": "东北话",
    "zh shandong": "山东话",
    "zh henan": "河南话",
    "zh shaanxi": "陕西话",
    "zh tianjin": "天津话",
    "zh hebei": "河北话",
    "zh gansu": "甘肃话",
    "zh guizhou": "贵州话",
    "zh yunnan": "云南话",
    "zh hubei": "湖北话",
    "zh anhui": "安徽话",
    "zh jiangxi": "江西话",
    "zh chongqing": "重庆话",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "ru": "俄语",
    "pt": "葡萄牙语",
    "it": "意大利语",
    "th": "泰语",
    "vi": "越南语",
    "id": "印尼语",
    "ms": "马来语",
    "ar": "阿拉伯语",
    "hi": "印地语",
}


def format_lang_label(code: str | None) -> str:
    if not code:
        return ""
    key = code.strip().lower().replace("zh-", "zh ", 1)
    if key in LANG_LABELS:
        return LANG_LABELS[key]
    if key.startswith("zh "):
        return f"中文·{key[3:]}"
    return code
