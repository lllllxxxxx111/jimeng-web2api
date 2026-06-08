
#!/usr/bin/env python3
"""
即梦数字人lipSync模块
完整流程: 上传图片→人脸检测→TTS→构造draft_content→生成
"""

__all__ = ['generate_lipsync', 'detect_face', 'generate_tts_audio', 'build_lipsync_draft', 'LIPSYNC_MODELS']

import json
import time
import uuid
from .client import _make_result


# lipSync模型配置
LIPSYNC_MODELS = {
    "master": {
        "model_req_key": "dreamina_lib_sync_image_master_1.5",
        "mode": "hq",
        "name": "大师",
    },
    "fast": {
        "model_req_key": "dreamina_lib_sync_image_quick_1.5",
        "mode": "hq_480",
        "name": "快速",
    },
    "normal": {
        "model_req_key": "dreamina_lib_sync_base",
        "mode": "standard",
        "name": "基础",
    },
}


def detect_face(client, image_uri: str) -> dict:
    """
    人脸检测

    Args:
        client: JimengClient实例
        image_uri: 图片URI

    Returns:
        dict: {success, data: {face_bbox, face_image_uri, mask_image_uri, face_count}}
    """
    r = client.signed_post("/mweb/v1/algo_proxy", {
        "scene": "video_lip_sync",
        "image_uri": image_uri,
    })

    if r.get("ret") != "0":
        return _make_result(False, error=f"人脸检测失败: ret={r.get('ret')}, {r.get('errmsg', '')}")

    data = r.get("data", {})
    faces = data.get("faces", [])
    if not faces:
        return _make_result(False, error="未检测到人脸")

    face = faces[0]
    bbox = face.get("bbox", [0, 0, 0, 0])

    w = data.get("width", 1)
    h = data.get("height", 1)
    if max(bbox) > 1:  # 像素坐标 -> 归一化
        bbox_norm = [bbox[0]/w, bbox[1]/h, bbox[2]/w, bbox[3]/h]
    else:
        bbox_norm = bbox

    face_uri = face.get("face_image_uri", image_uri)
    mask_uri = face.get("mask_image_uri", image_uri)

    return _make_result(True, {
        "face_bbox": bbox_norm,
        "face_image_uri": face_uri,
        "mask_image_uri": mask_uri,
        "face_count": len(faces),
    })


def generate_tts_audio(client, text: str, voice_id: str = "7597003459665072686") -> dict:
    """
    生成TTS音频并上传获取vid

    Args:
        client: JimengClient实例
        text: 文本
        voice_id: 音色ID

    Returns:
        dict: {success, data: {vid, duration, audio_data}}
    """
    from .tts import generate_speech
    from .upload import upload_audio
    import base64
    import tempfile
    import os

    # 生成TTS
    tts_result = generate_speech(client, text, voice_id)
    if not tts_result["success"]:
        return tts_result

    audio_data = tts_result["data"]["audio_base64"]
    audio_bytes = tts_result["data"]["audio_bytes"]

    # 保存临时文件并上传
    tmp_path = os.path.join(tempfile.gettempdir(), f"tts_{uuid.uuid4().hex[:8]}.mp3")
    try:
        with open(tmp_path, "wb") as f:
            f.write(audio_bytes)

        upload_result = upload_audio(tmp_path)
        if not upload_result["success"]:
            return upload_result

        vid = upload_result["data"]["vid"]
        duration_ms = int(len(audio_bytes) * 8 / 128)

        return _make_result(True, {
            "vid": vid,
            "duration": duration_ms,
            "audio_data": audio_data,
        })
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def build_lipsync_draft(image_uri: str, face_info: dict, tts_info: dict,
                        text: str, voice_id: str, voice_name: str,
                        model: str, mode: str) -> dict:
    """构造lipSync draft_content（严格按照浏览器截获格式）"""
    face_img_uri = face_info.get("face_image_uri", image_uri)
    mask_img_uri = face_info.get("mask_image_uri", image_uri)
    face_bbox = face_info.get("face_bbox", [0, 0, 0.87, 0.995])

    comp_id = str(uuid.uuid4())

    draft_content = {
        "type": "draft",
        "id": str(uuid.uuid4()),
        "min_version": "3.1.4",
        "min_features": [],
        "is_from_tsn": True,
        "version": "3.1.4",
        "main_component_id": comp_id,
        "component_list": [{
            "type": "video_base_component",
            "id": comp_id,
            "min_version": "1.0.0",
            "aigc_mode": "workbench",
            "gen_type": 24,  # 关键：lipSync的gen_type
            "metadata": {
                "type": "",
                "id": str(uuid.uuid4()),
                "created_platform": 3,
                "created_platform_version": "",
                "created_time_in_ms": str(int(time.time() * 1000)),
                "created_did": "",
            },
            "generate_type": "lip_sync",
            "abilities": {
                "type": "",
                "id": str(uuid.uuid4()),
                "lip_sync": {
                    "type": "",
                    "id": str(uuid.uuid4()),
                    "min_version": "1.0.0",
                    "reference_type": "image",
                    "image": {
                        "type": "image",
                        "id": str(uuid.uuid4()),
                        "source_from": "upload",
                        "platform_type": 1,
                        "name": "",
                        "image_uri": image_uri,
                        "width": 200,
                        "height": 200,
                        "format": "",
                        "uri": image_uri,
                    },
                    "audio": {  # 关键：audio字段
                        "type": "audio",
                        "id": str(uuid.uuid4()),
                        "source_from": "produced",
                        "vid": tts_info.get("vid", ""),
                        "duration": tts_info.get("duration", 8000),
                        "name": "",
                    },
                    "audio_effect_id": "178740584",  # 默认loki_effect_id
                    "audio_resource_id": voice_id,
                    "audio_tone_id": voice_name,
                    "audio_speed": 1,
                    "audio_item_platform": 1,
                    "tts_content": text,
                    "mode": mode,
                    "supported_modes": ["hq", "hq_480"],
                    "seed": str(int(time.time()) % 1000000000),
                    "prompt": text,
                    "model_req_key": model,
                    "selected_face": {
                        "type": "",
                        "id": str(uuid.uuid4()),
                        "face_bbox": face_bbox,
                        "face_image": {
                            "type": "image",
                            "id": str(uuid.uuid4()),
                            "source_from": "upload",
                            "platform_type": 1,
                            "name": "",
                            "image_uri": face_img_uri,
                            "width": 0,
                            "height": 0,
                            "format": "",
                            "uri": face_img_uri,
                        },
                        "mask_image": {
                            "type": "image",
                            "id": str(uuid.uuid4()),
                            "source_from": "upload",
                            "platform_type": 1,
                            "name": "",
                            "image_uri": mask_img_uri,
                            "width": 0,
                            "height": 0,
                            "format": "",
                            "uri": mask_img_uri,
                        },
                    },
                    "before_silence_millisecond": 0,
                    "after_silence_millisecond": 0,
                },
            },
        }],
    }
    return draft_content


def generate_lipsync(client, image_path: str, text: str,
                     voice_id: str = "7597003459665072686",
                     voice_name: str = "直爽女大",
                     mode: str = "fast",
                     image_uri: str = "",
                     auto_wait: bool = False) -> dict:
    """
    生成数字人lipSync视频

    完整流程: 上传图片 → 人脸检测 → TTS → 构造draft → 生成

    Args:
        client: JimengClient实例
        image_path: 本地图片路径（与image_uri二选一）
        text: 说话文本
        voice_id: 音色ID
        voice_name: 音色名称
        mode: 模式 ("master" / "fast" / "normal")
        image_uri: 已上传图片URI（可选，跳过上传步骤）
        auto_wait: 是否自动等待完成

    Returns:
        dict: {success, data: {history_id, status}}
    """
    model_cfg = LIPSYNC_MODELS.get(mode)
    if not model_cfg:
        return _make_result(False, error=f"不支持的模式: {mode}，可用: {list(LIPSYNC_MODELS.keys())}")

    model = model_cfg["model_req_key"]
    lip_mode = model_cfg["mode"]

    # Step 0: 上传图片
    if not image_uri:
        from .upload import upload_image_from_buffer
        with open(image_path, 'rb') as f:
            image_data = f.read()
        filename = image_path.split('/')[-1] if '/' in image_path else image_path
        upload_result = upload_image_from_buffer(client, image_data, filename)
        if not upload_result["success"]:
            return upload_result
        image_uri = upload_result["data"]["image_uri"]

    # Step 1: 人脸检测
    face_result = detect_face(client, image_uri)
    if not face_result["success"]:
        # 使用默认人脸信息
        face_info = {
            "face_bbox": [0, 0, 0.87, 0.995],
            "face_image_uri": image_uri,
            "mask_image_uri": image_uri,
            "face_count": 1,
        }
    else:
        face_info = face_result["data"]

    # Step 2: TTS
    tts_result = generate_tts_audio(client, text, voice_id)
    if not tts_result["success"]:
        return tts_result
    tts_info = tts_result["data"]

    # Step 3: 构造draft_content
    draft_content = build_lipsync_draft(
        image_uri, face_info, tts_info, text,
        voice_id, voice_name, model, lip_mode,
    )

    submit_id = client.get_submit_id()
    duration = tts_info.get("duration", 8000) / 1000.0

    # Step 4: 提交生成
    gen_body = {
        "extend": {
            "root_model": model,
            "history_category": "normal",
            "index": 0,
            "is_process_required": True,
            "workspace_id": 13683664687628,
            "m_video_commerce_info": {
                "amount": 0,
                "benefit_type": f"lip_sync_avatar_omni_15_{mode}",
                "resource_id": "generate_video",
                "resource_id_type": "str",
                "resource_sub_type": "aigc",
            },
            "m_video_commerce_info_list": [{
                "amount": 0,
                "benefit_type": f"lip_sync_avatar_omni_15_{mode}",
                "resource_id": "generate_video",
                "resource_id_type": "str",
                "resource_sub_type": "aigc",
            }],
        },
        "submit_id": submit_id,
        "metrics_extra": json.dumps({
            "isDefaultSeed": 1,
            "originSubmitId": submit_id,
            "isRegenerate": False,
            "enterFrom": "click",
            "position": "page_bottom_box",
            "detectedFaceCount": face_info.get("face_count", 1),
            "recommendedVoiceIds": [voice_id],
            "sceneOptions": json.dumps([{
                "type": "video",
                "scene": "LipSync",
                "modelReqKey": model,
                "videoDuration": duration,
                "reportParams": {
                    "enterSource": "generate",
                    "vipSource": "generate",
                    "useVipFunctionDetailsReporterHoc": True,
                },
            }]),
        }),
        "draft_content": json.dumps(draft_content, ensure_ascii=False),
        "http_common_info": {"aid": 513695},
    }

    extra_params = {
        "da_version": "3.3.9",
        "os": "windows",
        "web_component_open_flag": "1",
        "web_version": "629266",
        "aigc_features": "app_lip_sync",
    }

    r = client.signed_post("/mweb/v1/aigc_draft/generate", gen_body,
                           extra_params=extra_params)

    if r.get("ret") == "0":
        aigc = r.get("data", {}).get("aigc_data", {})
        history_id = aigc.get("history_record_id", "")

        result = _make_result(True, {
            "history_id": history_id,
            "submit_id": submit_id,
            "status": aigc.get("status", ""),
            "mode": mode,
            "model": model,
            "voice_id": voice_id,
            "voice_name": voice_name,
        })

        # 自动等待
        if auto_wait and history_id:
            from .tasks import wait_for_completion
            wait_result = wait_for_completion(client, history_id)
            if wait_result["success"]:
                result["data"]["assets"] = wait_result["data"]["assets"]
                result["data"]["elapsed"] = wait_result["data"]["elapsed"]
                result["data"]["status"] = "success"

        return result

    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")
