#!/usr/bin/env python3
"""
即梦图片生成模块
支持文生图 (text_to_image) 和图生图 (image_to_image)
逆向自 iptag/jimeng-api + 浏览器抓包
"""

__all__ = ['text_to_image', 'image_to_image', 'IMAGE_MODELS']

import json
import time
import uuid
from .client import _make_result


# ============ 图片模型 ============
IMAGE_MODELS = {
    "high_aes_general_v50": "Seedream 5.0 Lite",
    "high_aes_general_v43": "图片 4.7",
    "high_aes_general_v42": "图片 4.6",
    "high_aes_general_v41": "图片 4.1",
    "high_aes_general_v40l": "图片 4.0L",
    "high_aes_general_v40": "图片 4.0",
    "high_aes_general_v30l_art_fangzhou:general_v3.0_18b": "图片 3.1",
    "high_aes_general_v30l:general_v3.0_18b": "图片 3.0",
}

VALID_RATIOS = ["21:9", "16:9", "3:2", "4:3", "1:1", "3:4", "2:3", "9:16"]

# 宽高比 -> image_ratio 数值（来自逆向）
RATIO_MAP = {
    "1:1": 1,
    "16:9": 0.5625,
    "9:16": 1.7778,
    "3:2": 0.6667,
    "2:3": 1.5,
    "4:3": 0.75,
    "3:4": 1.3333,
    "21:9": 0.4286,
}

RESOLUTION_MAP = {
    "1k": {"width": 1024, "height": 1024, "type": "1k"},
    "2k": {"width": 2048, "height": 2048, "type": "2k"},
    "4k": {"width": 4096, "height": 4096, "type": "4k"},
}


def _get_resolution_info(ratio: str, resolution: str = "2k") -> dict:
    """根据比例和分辨率返回尺寸信息"""
    base = {"1k": 1024, "2k": 2048, "4k": 4096}.get(resolution, 2048)
    ratio_wh = {
        "1:1": (1, 1), "16:9": (16, 9), "9:16": (9, 16),
        "3:2": (3, 2), "2:3": (2, 3), "4:3": (4, 3),
        "3:4": (3, 4), "21:9": (21, 9),
    }
    rw, rh = ratio_wh.get(ratio, (1, 1))
    if rw >= rh:
        w = base
        h = int(base * rh / rw)
    else:
        h = base
        w = int(base * rw / rh)
    # 确保是偶数
    w = w // 2 * 2
    h = h // 2 * 2
    return {"width": w, "height": h, "resolution_type": resolution}


def _build_image_draft(prompt: str, model: str, ratio: str, resolution: str,
                       negative_prompt: str = "", seed: int = None,
                       image_uri: str = None, strength: float = 0.5,
                       num_images: int = 4) -> dict:
    """构造图片生成的 draft_content（完整格式，逆向自浏览器）"""
    comp_id = str(uuid.uuid4())
    res_info = _get_resolution_info(ratio, resolution)
    image_ratio = RATIO_MAP.get(ratio, 1)

    if seed is None:
        seed = int(time.time() * 1000) % 4294967295

    is_blend = image_uri is not None
    generate_type = "blend" if is_blend else "generate"

    # blend 模式 prompt 需要 ## 前缀（1张图=##，2张=####）
    actual_prompt = "##" + prompt if is_blend else prompt

    # 核心参数
    core_param = {
        "type": "",
        "id": str(uuid.uuid4()),
        "model": model,
        "prompt": actual_prompt,
        "sample_strength": strength if is_blend else 0.5,
        "large_image_info": {
            "type": "",
            "id": str(uuid.uuid4()),
            "min_version": "3.0.2",
            "height": res_info["height"],
            "width": res_info["width"],
            "resolution_type": res_info["resolution_type"],
        },
        "intelligent_ratio": False,
        "image_ratio": image_ratio,
        "negative_prompt": negative_prompt,
        "seed": seed,
    }

    # abilities 内层
    if is_blend:
        # 图生图 (blend)
        ability_inner = {
            "type": "",
            "id": str(uuid.uuid4()),
            "min_version": "3.2.9",
            "min_features": [],
            "core_param": core_param,
            "ability_list": [{
                "type": "",
                "id": str(uuid.uuid4()),
                "name": "byte_edit",
                "image_uri_list": [image_uri],
                "image_list": [{
                    "type": "image",
                    "id": str(uuid.uuid4()),
                    "source_from": "upload",
                    "platform_type": 1,
                    "name": "",
                    "image_uri": image_uri,
                    "width": 0,
                    "height": 0,
                    "format": "",
                    "uri": image_uri,
                }],
                "strength": strength,
            }],
            "prompt_placeholder_info_list": [{
                "type": "",
                "id": str(uuid.uuid4()),
                "ability_index": 0,
            }],
            "postedit_param": {
                "type": "",
                "id": str(uuid.uuid4()),
                "generate_type": 0,
            },
        }
    else:
        # 文生图 (generate)
        ability_inner = {
            "type": "",
            "id": str(uuid.uuid4()),
            "core_param": core_param,
            "gen_option": {
                "type": "",
                "id": str(uuid.uuid4()),
                "generate_all": False,
                "gen_count": num_images,
            },
        }

    draft_content = {
        "type": "draft",
        "id": str(uuid.uuid4()),
        "min_version": "3.2.9" if is_blend else "3.0.2",
        "min_features": [],
        "is_from_tsn": True,
        "version": "3.3.9",
        "main_component_id": comp_id,
        "component_list": [{
            "type": "image_base_component",
            "id": comp_id,
            "min_version": "3.0.2",
            "aigc_mode": "workbench",
            "metadata": {
                "type": "",
                "id": str(uuid.uuid4()),
                "created_platform": 3,
                "created_platform_version": "",
                "created_time_in_ms": str(int(time.time() * 1000)),
                "created_did": "",
            },
            "generate_type": generate_type,
            "abilities": {
                "type": "",
                "id": str(uuid.uuid4()),
                generate_type: ability_inner,
            },
        }],
    }

    return draft_content


def text_to_image(client, prompt: str, model: str = "high_aes_general_v50",
                  ratio: str = "1:1", resolution: str = "2k",
                  negative_prompt: str = "", seed: int = None,
                  num_images: int = 4, auto_wait: bool = False,
                  save_dir: str = "./output") -> dict:
    """
    文生图

    Args:
        client: JimengClient实例
        prompt: 提示词
        model: 模型名称 (如 high_aes_general_v50)
        ratio: 宽高比 (如 1:1, 16:9)
        resolution: 分辨率 (1k/2k/4k)
        negative_prompt: 负面提示词
        seed: 随机种子
        num_images: 生成数量 (1-4, 默认4)
        auto_wait: 是否自动等待完成并下载
        save_dir: auto_wait=True时的保存目录

    Returns:
        dict: {success, data: {history_id, status, item_list}}
    """
    if not 1 <= num_images <= 4:
        return _make_result(False, error="num_images必须在1-4之间")
    if model not in IMAGE_MODELS:
        return _make_result(False, error=f"不支持的模型: {model}，可用: {list(IMAGE_MODELS.keys())}")
    if ratio not in VALID_RATIOS:
        return _make_result(False, error=f"不支持的比例: {ratio}，可用: {VALID_RATIOS}")

    submit_id = client.get_submit_id()
    draft_content = _build_image_draft(
        prompt=prompt, model=model, ratio=ratio, resolution=resolution,
        negative_prompt=negative_prompt, seed=seed, num_images=num_images,
    )

    metrics_extra = json.dumps({
        "promptSource": "custom",
        "generateCount": 1,
        "enterFrom": "click",
        "sceneOptions": json.dumps([{
            "type": "image",
            "scene": "ImageBasicGenerate",
            "modelReqKey": model,
            "resolutionType": _get_resolution_info(ratio, resolution)["resolution_type"],
            "abilityList": [],
            "reportParams": {
                "enterSource": "generate",
                "vipSource": "generate",
                "extraVipFunctionKey": f"{model}-{_get_resolution_info(ratio, resolution)['resolution_type']}",
                "useVipFunctionDetailsReporterHoc": True,
            },
            "benefitCount": num_images,
        }]),
        "generateId": submit_id,
        "isRegenerate": False,
    }, ensure_ascii=False)

    body = {
        "extend": {"root_model": model},
        "submit_id": submit_id,
        "metrics_extra": metrics_extra,
        "draft_content": json.dumps(draft_content, ensure_ascii=False),
        "http_common_info": {"aid": 513695},
    }

    extra_params = {
        "da_version": "3.3.17",
        "os": "linux",
        "web_component_open_flag": "1",
        "web_version": "7.5.0",
        "aigc_features": "app_lip_sync",
        "commerce_with_input_video": "1",
    }

    r = client.signed_post("/mweb/v1/aigc_draft/generate", body,
                           extra_params=extra_params)

    if r.get("ret") == "0":
        aigc = r.get("data", {}).get("aigc_data", {})
        result = _make_result(True, {
            "history_id": aigc.get("history_record_id", ""),
            "submit_id": submit_id,
            "status": aigc.get("status", ""),
            "item_list": aigc.get("item_list", []),
        })
        if auto_wait:
            from .utils import auto_wait_and_download
            return auto_wait_and_download(client, result, save_dir=save_dir)
        return result
    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def image_to_image(client, image_url: str, prompt: str = "",
                   model: str = "high_aes_general_v50",
                   ratio: str = "1:1", resolution: str = "2k",
                   strength: float = 0.5, num_images: int = 4,
                   seed: int = None,
                   auto_wait: bool = False,
                   save_dir: str = "./output") -> dict:
    """
    图生图（blend模式）

    Args:
        client: JimengClient实例
        image_uri: 已上传图片的URI
        prompt: 提示词
        model: 模型名称
        ratio: 宽高比
        resolution: 分辨率
        strength: 图片影响强度 (0~1)
        num_images: 生成数量 (1-4, 默认4)
        auto_wait: 是否自动等待完成并下载
        save_dir: auto_wait=True时的保存目录

    Returns:
        dict: {success, data: {history_id, status, item_list}}
    """
    if not 1 <= num_images <= 4:
        return _make_result(False, error="num_images必须在1-4之间")
    if model not in IMAGE_MODELS:
        return _make_result(False, error=f"不支持的模型: {model}，可用: {list(IMAGE_MODELS.keys())}")

    # 如果传入的是URL，先上传获取URI
    if image_url.startswith('http'):
        from jimeng_client.upload import upload_image_from_url
        upload_r = upload_image_from_url(client, image_url)
        if not upload_r.get('success'):
            return _make_result(False, error=f"图片上传失败: {upload_r.get('error')}")
        image_uri = upload_r['data']['image_uri']
    else:
        image_uri = image_url  # 已经是URI格式

    submit_id = client.get_submit_id()
    draft_content = _build_image_draft(
        prompt=prompt, model=model, ratio=ratio, resolution=resolution,
        seed=seed, image_uri=image_uri, strength=strength, num_images=num_images,
    )

    metrics_extra = json.dumps({
        "prompt": prompt,
        "generate_type": model,
        "ratio": ratio,
        "resolution": _get_resolution_info(ratio, resolution)["resolution_type"],
        "benefitCount": num_images,
        "isDefaultSeed": 1,
        "originSubmitId": submit_id,
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
    }, ensure_ascii=False)

    body = {
        "extend": {"root_model": model},
        "submit_id": submit_id,
        "metrics_extra": metrics_extra,
        "draft_content": json.dumps(draft_content, ensure_ascii=False),
        "http_common_info": {"aid": 513695},
    }

    extra_params = {
        "da_version": "3.3.17",
        "os": "linux",
        "web_component_open_flag": "1",
        "web_version": "7.5.0",
        "aigc_features": "app_lip_sync",
        "commerce_with_input_video": "1",
    }

    r = client.signed_post("/mweb/v1/aigc_draft/generate", body,
                           extra_params=extra_params)

    if r.get("ret") == "0":
        aigc = r.get("data", {}).get("aigc_data", {})
        result = _make_result(True, {
            "history_id": aigc.get("history_record_id", ""),
            "submit_id": submit_id,
            "status": aigc.get("status", ""),
            "item_list": aigc.get("item_list", []),
        })
        if auto_wait:
            from .utils import auto_wait_and_download
            return auto_wait_and_download(client, result, save_dir=save_dir)
        return result
    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")
