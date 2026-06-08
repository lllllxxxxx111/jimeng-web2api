#!/usr/bin/env python3
"""
即梦视频生成模块
支持文生视频 (text_to_video) 和图生视频 (image_to_video)
逆向自浏览器抓包 (2026-05-30)
"""

__all__ = ['text_to_video', 'image_to_video', 'VIDEO_MODELS']

import json
import time
import uuid
from .client import _make_result


# ============ 视频模型 ============
# 浏览器下拉菜单实际模型（2026-05-30 抓包）
VIDEO_MODELS = {
    "seedance2.0fast": {
        "model_req_key": "dreamina_seedance_40",
        "benefit_type": "dreamina_seedance_20_fast",
        "name": "Seedance 2.0 Fast",
    },
    "seedance2.0": {
        "model_req_key": "dreamina_seedance_40_pro",
        "benefit_type": "dreamina_video_seedance_20_pro",
        "name": "Seedance 2.0",
    },
    "seedance2.0fast_vip": {
        "model_req_key": "dreamina_seedance_40",
        "benefit_type": "dreamina_seedance_20_fast",
        "name": "Seedance 2.0 Fast VIP",
        "is_vip": True,
    },
    "seedance2.0_vip": {
        "model_req_key": "dreamina_seedance_40_pro",
        "benefit_type": "dreamina_video_seedance_20_pro",
        "name": "Seedance 2.0 VIP",
        "is_vip": True,
    },
    "seedance1.0": {
        "model_req_key": "dreamina_ic_generate_video_model_vgfm_3.5",
        "benefit_type": "dreamina_video_seedance_15",
        "name": "Seedance 1.0",
    },
    "seedance1.0fast": {
        "model_req_key": "dreamina_ic_generate_video_model_vgfm_3.5_fast",
        "benefit_type": "dreamina_video_seedance_15",
        "name": "Seedance 1.0 Fast",
    },
    "jimeng-video-3.0": {
        "model_req_key": "dreamina_ic_generate_video_model_vgfm_3.5_pro",
        "benefit_type": "dreamina_video_seedance_15_pro",
        "name": "即梦视频 3.0",
    },
}

VALID_VIDEO_RATIOS = ["16:9", "9:16", "1:1"]


def _build_video_draft(prompt: str, model_req_key: str, ratio: str,
                       duration: int, seed: int = None,
                       first_frame_image: dict = None,
                       end_frame_image: dict = None) -> dict:
    """构造视频生成的 draft_content（完全匹配浏览器格式）"""
    comp_id = str(uuid.uuid4())

    if seed is None:
        seed = int(time.time() * 1000) % 4294967295

    duration_ms = duration * 1000

    # video_gen_inputs
    video_input = {
        "type": "",
        "id": str(uuid.uuid4()),
        "min_version": "3.0.5",
        "prompt": prompt,
        "video_mode": 2,
        "fps": 24,
        "duration_ms": duration_ms,
        "first_frame_image": first_frame_image,
        "end_frame_image": end_frame_image,
        "idip_meta_list": [],
    }

    # video_task_extra（浏览器格式）
    video_task_extra = json.dumps({
        "isDefaultSeed": 1,
        "originSubmitId": "",  # 会在 text_to_video 中替换
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
        "functionMode": "first_last_frames",
        "sceneOptions": "[]",  # 会在 text_to_video 中替换
        "batchNumber": 1,
        "submitGroupId": "",  # 会在 text_to_video 中替换
        "hasRejectedAudit": 0,
    }, ensure_ascii=False)

    draft_content = {
        "type": "draft",
        "id": str(uuid.uuid4()),
        "min_version": "3.0.5",
        "min_features": [],
        "is_from_tsn": True,
        "version": "3.3.17",
        "main_component_id": comp_id,
        "component_list": [{
            "type": "video_base_component",
            "id": comp_id,
            "min_version": "3.0.5",
            "aigc_mode": "workbench",
            "metadata": {
                "type": "",
                "id": str(uuid.uuid4()),
                "created_platform": 3,
                "created_platform_version": "",
                "created_time_in_ms": str(int(time.time() * 1000)),
                "created_did": "",
            },
            "generate_type": "gen_video",
            "abilities": {
                "type": "",
                "id": str(uuid.uuid4()),
                "gen_video": {
                    "id": str(uuid.uuid4()),
                    "type": "",
                    "text_to_video_params": {
                        "type": "",
                        "id": str(uuid.uuid4()),
                        "video_gen_inputs": [video_input],
                        "video_aspect_ratio": ratio,
                        "seed": seed,
                        "model_req_key": model_req_key,
                        "priority": 0,
                    },
                    "video_task_extra": video_task_extra,
                },
            },
            "process_type": 1,
        }],
    }

    return draft_content


def text_to_video(client, prompt: str, model: str = "seedance2.0fast",
                  duration: int = 5, ratio: str = "16:9",
                  auto_wait: bool = False, save_dir: str = "./output") -> dict:
    """
    文生视频

    Args:
        client: JimengClient实例
        prompt: 提示词
        model: 模型名称
        duration: 视频时长（秒）
        ratio: 宽高比 (16:9, 9:16, 1:1)
        auto_wait: 是否自动等待完成并下载
        save_dir: auto_wait=True时的保存目录

    Returns:
        dict: {success, data: {history_id, status}}
    """
    if model not in VIDEO_MODELS:
        return _make_result(False, error=f"不支持的模型: {model}，可用: {list(VIDEO_MODELS.keys())}")
    if ratio not in VALID_VIDEO_RATIOS:
        return _make_result(False, error=f"不支持的比例: {ratio}，可用: {VALID_VIDEO_RATIOS}")

    model_cfg = VIDEO_MODELS[model]
    submit_id = client.get_submit_id()
    submit_group_id = str(uuid.uuid4())

    draft_content = _build_video_draft(
        prompt=prompt, model_req_key=model_cfg["model_req_key"],
        ratio=ratio, duration=duration,
    )

    # 更新 video_task_extra 中的动态字段
    video_task_extra = json.loads(
        draft_content["component_list"][0]["abilities"]["gen_video"]["video_task_extra"]
    )
    video_task_extra["originSubmitId"] = submit_id
    video_task_extra["submitGroupId"] = submit_group_id
    scene_options = [{
        "type": "video",
        "scene": "BasicVideoGenerateButton",
        "resolution": "720p",
        "modelReqKey": model_cfg["model_req_key"],
        "videoDuration": duration,
        "batchNumber": 1,
        "useSeedanceFast5sFreeTrial": False,
        "reportParams": {
            "enterSource": "generate",
            "vipSource": "generate",
            "extraVipFunctionKey": f"{model_cfg['model_req_key']}-720p",
            "useVipFunctionDetailsReporterHoc": True,
        },
        "materialTypes": [],
    }]
    video_task_extra["sceneOptions"] = json.dumps(scene_options)
    draft_content["component_list"][0]["abilities"]["gen_video"]["video_task_extra"] = json.dumps(video_task_extra)

    # metrics_extra（浏览器格式，sceneOptions 嵌套）
    metrics_extra = json.dumps({
        "isDefaultSeed": 1,
        "originSubmitId": submit_id,
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
        "functionMode": "first_last_frames",
        "sceneOptions": json.dumps(scene_options),
    }, ensure_ascii=False)

    commerce_info = {
        "amount": 0,
        "benefit_type": model_cfg["benefit_type"],
        "resource_id": "generate_video",
        "resource_id_type": "str",
        "resource_sub_type": "aigc",
    }

    body = {
        "extend": {
            "root_model": model_cfg["model_req_key"],
            "m_video_commerce_info": commerce_info,
            "m_video_commerce_info_list": [commerce_info],
        },
        "submit_id": submit_id,
        "metrics_extra": metrics_extra,
        "draft_content": json.dumps(draft_content, ensure_ascii=False),
        "http_common_info": {"aid": 513695},
    }

    extra_params = {
        "da_version": "3.3.17",
        "os": "linux",
        "web_component_open_flag": "1",
        "commerce_with_input_video": "1",
        "web_version": "7.5.0",
        "aigc_features": "app_lip_sync",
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


def image_to_video(client, image_uri: str, prompt: str = "",
                   model: str = "seedance2.0fast", duration: int = 5,
                   ratio: str = "16:9", last_frame_uri: str = "",
                   auto_wait: bool = False, save_dir: str = "./output") -> dict:
    """
    图生视频

    Args:
        client: JimengClient实例
        image_uri: 已上传图片的URI
        prompt: 运动描述（可选）
        model: 模型名称
        duration: 视频时长（秒）
        ratio: 宽高比
        auto_wait: 是否自动等待完成并下载
        save_dir: auto_wait=True时的保存目录

    Returns:
        dict: {success, data: {history_id, status}}
    """
    if model not in VIDEO_MODELS:
        return _make_result(False, error=f"不支持的模型: {model}，可用: {list(VIDEO_MODELS.keys())}")

    model_cfg = VIDEO_MODELS[model]
    submit_id = client.get_submit_id()
    submit_group_id = str(uuid.uuid4())

    # 构造 first_frame_image
    first_frame = {
        "format": "",
        "height": 0,
        "id": str(uuid.uuid4()),
        "image_uri": image_uri,
        "name": "",
        "platform_type": 1,
        "source_from": "upload",
        "type": "image",
        "uri": image_uri,
        "width": 0,
    }

    # 构造 end_frame_image (如果提供了尾帧)
    end_frame = None
    if last_frame_uri:
        end_frame = {
            "format": "",
            "height": 0,
            "id": str(uuid.uuid4()),
            "image_uri": last_frame_uri,
            "name": "",
            "platform_type": 1,
            "source_from": "upload",
            "type": "image",
            "uri": last_frame_uri,
            "width": 0,
        }

    draft_content = _build_video_draft(
        prompt=prompt, model_req_key=model_cfg["model_req_key"],
        ratio=ratio, duration=duration, first_frame_image=first_frame,
        end_frame_image=end_frame,
    )

    # 更新 video_task_extra
    video_task_extra = json.loads(
        draft_content["component_list"][0]["abilities"]["gen_video"]["video_task_extra"]
    )
    video_task_extra["originSubmitId"] = submit_id
    video_task_extra["submitGroupId"] = submit_group_id
    scene_options = [{
        "type": "video",
        "scene": "BasicVideoGenerateButton",
        "resolution": "720p",
        "modelReqKey": model_cfg["model_req_key"],
        "videoDuration": duration,
        "batchNumber": 1,
        "useSeedanceFast5sFreeTrial": False,
        "reportParams": {
            "enterSource": "generate",
            "vipSource": "generate",
            "extraVipFunctionKey": f"{model_cfg['model_req_key']}-720p",
            "useVipFunctionDetailsReporterHoc": True,
        },
        "materialTypes": [],
    }]
    video_task_extra["sceneOptions"] = json.dumps(scene_options)
    draft_content["component_list"][0]["abilities"]["gen_video"]["video_task_extra"] = json.dumps(video_task_extra)

    metrics_extra = json.dumps({
        "isDefaultSeed": 1,
        "originSubmitId": submit_id,
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
        "functionMode": "first_last_frames",
        "sceneOptions": json.dumps(scene_options),
    }, ensure_ascii=False)

    commerce_info = {
        "amount": 0,
        "benefit_type": model_cfg["benefit_type"],
        "resource_id": "generate_video",
        "resource_id_type": "str",
        "resource_sub_type": "aigc",
    }

    body = {
        "extend": {
            "root_model": model_cfg["model_req_key"],
            "m_video_commerce_info": commerce_info,
            "m_video_commerce_info_list": [commerce_info],
        },
        "submit_id": submit_id,
        "metrics_extra": metrics_extra,
        "draft_content": json.dumps(draft_content, ensure_ascii=False),
        "http_common_info": {"aid": 513695},
    }

    extra_params = {
        "da_version": "3.3.17",
        "os": "linux",
        "web_component_open_flag": "1",
        "commerce_with_input_video": "1",
        "web_version": "7.5.0",
        "aigc_features": "app_lip_sync",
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
