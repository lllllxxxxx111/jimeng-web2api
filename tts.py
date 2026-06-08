
#!/usr/bin/env python3
"""
即梦TTS配音模块
生成语音音频，支持59个预设音色
"""

__all__ = ['generate_speech', 'get_voice_list', 'find_voice']

import json
import os
import base64
from .client import _make_result


# 音色列表文件路径
VOICE_LIST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "voice-list.json")


def _load_voice_list() -> list:
    """从voice-list.json加载音色列表"""
    if not os.path.exists(VOICE_LIST_PATH):
        # 尝试从skill目录加载
        alt_path = "/opt/data/skills/dreamina-cli/references/voice-list.json"
        if os.path.exists(alt_path):
            with open(alt_path, "r", encoding="utf-8") as f:
                return json.load(f)
        return []
    with open(VOICE_LIST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# 预加载音色列表
VOICE_LIST = _load_voice_list()


def get_voice_list(client=None) -> dict:
    """
    获取所有可用音色列表

    Returns:
        dict: {success, data: [{id, name, tags, emotions, lokiEffectId}, ...]}
    """
    voices = []
    for v in VOICE_LIST:
        voices.append({
            "id": v.get("id"),
            "name": v.get("name"),
            "gender": v.get("tags", {}).get("gender", ""),
            "age": v.get("tags", {}).get("age", ""),
            "accent": v.get("tags", {}).get("accent", ""),
            "emotions": v.get("emotions", []),
            "loki_effect_id": v.get("lokiEffectId", ""),
        })
    return _make_result(True, voices)


def find_voice(name: str = "", gender: str = "") -> list:
    """根据名称或性别查找音色"""
    results = []
    for v in VOICE_LIST:
        if name and name not in v.get("name", ""):
            continue
        if gender and v.get("tags", {}).get("gender", "") != gender:
            continue
        results.append(v)
    return results


def generate_speech(client, text: str, voice_id: str = "7597003459665072686",
                    voice_name: str = "", speed: float = 1.0,
                    format: str = "mp3", sample_rate: int = 24000,
                    save_path: str = "") -> dict:
    """
    生成TTS语音

    Args:
        client: JimengClient实例
        text: 要转换的文本
        voice_id: 音色ID (默认"直爽女大")
        voice_name: 音色名称（可选，用于日志）
        speed: 语速 (1.0 = 正常)
        format: 音频格式 (mp3)
        sample_rate: 采样率
        save_path: 可选保存路径

    Returns:
        dict: {success, data: {audio_base64, audio_bytes, duration_ms}}
    """
    if not text:
        return _make_result(False, error="text不能为空")

    babi_param = json.dumps({
        "scenario": "aigc_edit",
        "feature_key": "edit",
        "feature_entrance": ["text_to_speech"],
        "feature_entrance_detail": ["card"],
    })

    speech_rate = int(speed)

    body = {
        "text": text,
        "id_info": {"id": voice_id, "item_platform": 1},
        "audio_config": {
            "format": format,
            "pitch_rate": 0,
            "sample_rate": sample_rate,
            "speech_rate": speech_rate,
        },
    }

    extra_headers = {
        "Referer": f"{client.base_url}/ai-tool/home?type=audio",
    }

    r = client.signed_post("/mweb/v1/tts_generate", body,
                           extra_params={"babi_param": babi_param},
                           extra_headers=extra_headers)

    if r.get("ret") == "0":
        data = r.get("data", {})
        audio_b64 = data.get("data", "")
        audio_bytes = base64.b64decode(audio_b64) if audio_b64 else b""
        duration_ms = int(len(audio_bytes) * 8 / 128) if audio_bytes else 0

        if save_path and audio_bytes:
            with open(save_path, "wb") as f:
                f.write(audio_bytes)

        return _make_result(True, {
            "audio_base64": audio_b64,
            "audio_bytes": audio_bytes,
            "duration_ms": duration_ms,
            "format": format,
            "voice_id": voice_id,
            "voice_name": voice_name,
        })

    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")
