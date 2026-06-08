#!/usr/bin/env python3
"""
即梦全能引用模式 (omni_reference)
支持动作模仿、多素材混合生成、首帧/尾帧控制
"""

__all__ = ['omni_generate', 'OMNI_MODELS']

import json
import time
import uuid
import re
from .client import _make_result
from .upload import upload_image_from_buffer, upload_image_from_url

# ============ 模型配置 ============
# omni_reference 仅支持 seedance 2.0 和 2.0-fast
OMNI_MODELS = {
    "seedance2.0fast": {
        "model_req_key": "dreamina_seedance_40",
        "benefit_type": "dreamina_seedance_20_fast_with_video",
        "name": "Seedance 2.0 Fast (全能模式)",
    },
    "seedance2.0": {
        "model_req_key": "dreamina_seedance_40_pro",
        "benefit_type": "dreamina_video_seedance_20_video_add",
        "name": "Seedance 2.0 (全能模式)",
    },
}

# 素材类型常量
MATERIAL_TYPE_IMAGE = 1
MATERIAL_TYPE_VIDEO = 2


def _parse_omni_prompt(prompt: str, material_registry: dict) -> list:
    """
    解析 omni_reference 模式的 prompt，将 @引用 拆解为 meta_list
    
    输入: "@image_file_1作为首帧，@image_file_2作为尾帧，运动动作模仿@video_file"
    输出: 交替的 text + material_ref 段
    
    Args:
        prompt: 包含@引用的提示词
        material_registry: 素材注册表 {name: {idx, type, ...}}
    
    Returns:
        list: meta_list
    """
    if not material_registry:
        return [{"meta_type": "text", "text": prompt}]
    
    # 收集所有可识别的引用名，长名优先匹配
    ref_names = sorted(material_registry.keys(), key=len, reverse=True)
    ref_pattern = '|'.join(re.escape(name) for name in ref_names)
    
    if not ref_pattern:
        return [{"meta_type": "text", "text": prompt}]
    
    pattern = re.compile(f'@({ref_pattern})')
    meta_list = []
    last_index = 0
    
    for match in pattern.finditer(prompt):
        # 文本段
        if match.start() > last_index:
            text_segment = prompt[last_index:match.start()]
            if text_segment:
                meta_list.append({"meta_type": "text", "text": text_segment})
        
        # 引用段
        ref_name = match.group(1)
        entry = material_registry.get(ref_name)
        if entry:
            meta_list.append({
                "meta_type": entry["type"],
                "text": "",
                "material_ref": {"material_idx": entry["idx"]},
            })
        
        last_index = match.end()
    
    # 尾部文本
    if last_index < len(prompt):
        meta_list.append({"meta_type": "text", "text": prompt[last_index:]})
    
    # 如果没有任何@引用，把整个prompt作为文本段
    if not meta_list:
        meta_list.append({"meta_type": "text", "text": prompt})
    
    return meta_list


def _build_material_entry(idx: int, material_type: str, **kwargs) -> dict:
    """构建单个素材条目"""
    if material_type == "image":
        return {
            "type": "",
            "id": str(uuid.uuid4()),
            "material_type": "image",
            "image_info": {
                "type": "image",
                "id": str(uuid.uuid4()),
                "source_from": "upload",
                "platform_type": 1,
                "name": "",
                "image_uri": kwargs.get("image_uri", ""),
                "width": kwargs.get("width", 0),
                "height": kwargs.get("height", 0),
                "format": kwargs.get("format", ""),
                "uri": kwargs.get("image_uri", ""),
            },
        }
    elif material_type == "video":
        return {
            "type": "",
            "id": str(uuid.uuid4()),
            "material_type": "video",
            "video_info": {
                "type": "video",
                "id": str(uuid.uuid4()),
                "source_from": "upload",
                "name": "",
                "vid": kwargs.get("vid", ""),
                "fps": 0,
                "width": kwargs.get("width", 0),
                "height": kwargs.get("height", 0),
                "duration": kwargs.get("duration_ms", 0),
            },
        }
    else:
        raise ValueError(f"不支持的素材类型: {material_type}")


def _build_omni_draft(
    prompt: str,
    model_req_key: str,
    ratio: str,
    duration_ms: int,
    material_list: list,
    meta_list: list,
    seed: int = None,
) -> dict:
    """
    构建 omni_reference 模式的 draft_content
    
    Args:
        prompt: 原始prompt（用于日志）
        model_req_key: 模型请求key
        ratio: 宽高比
        duration_ms: 视频时长（毫秒）
        material_list: 素材列表
        meta_list: 解析后的meta_list
        seed: 随机种子
    
    Returns:
        dict: draft_content
    """
    if seed is None:
        seed = int(time.time() * 1000) % 4294967295
    
    component_id = str(uuid.uuid4())
    
    return {
        "type": "draft",
        "id": str(uuid.uuid4()),
        "min_version": "3.3.9",
        "min_features": ["AIGC_Video_UnifiedEdit"],
        "is_from_tsn": True,
        "version": "3.3.9",
        "main_component_id": component_id,
        "component_list": [{
            "type": "video_base_component",
            "id": component_id,
            "min_version": "1.0.0",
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
                        "video_gen_inputs": [{
                            "type": "",
                            "id": str(uuid.uuid4()),
                            "min_version": "3.3.9",
                            "prompt": "",
                            "video_mode": 2,
                            "fps": 24,
                            "duration_ms": duration_ms,
                            "unified_edit_input": {
                                "type": "",
                                "id": str(uuid.uuid4()),
                                "material_list": material_list,
                                "meta_list": meta_list,
                            },
                            "idip_meta_list": [],
                        }],
                        "video_aspect_ratio": ratio,
                        "seed": seed,
                        "model_req_key": model_req_key,
                        "priority": 0,
                    },
                    "video_task_extra": "",  # 会在调用时填充
                },
            },
            "process_type": 1,
        }],
    }


def omni_generate(
    client,
    prompt: str,
    materials: list,
    model: str = "seedance2.0fast",
    duration: int = 5,
    ratio: str = "16:9",
    auto_wait: bool = False,
    save_dir: str = "./output",
) -> dict:
    """
    全能引用模式生成视频
    
    支持：
    - 动作模仿（视频参考）
    - 首帧/尾帧控制（图片参考）
    - 多素材混合生成
    
    Args:
        client: JimengClient实例
        prompt: 提示词，使用 @素材名 引用素材
            示例: "@video_1的动作，@image_1作为首帧，一只猫在跳舞"
        materials: 素材列表，每项为 dict:
            {
                "name": "video_1",  # 引用名称
                "type": "video",    # "image" 或 "video"
                "source": "path_or_url",  # 文件路径或URL
            }
        model: 模型名称 (seedance2.0fast 或 seedance2.0)
        duration: 视频时长（秒），4-15
        ratio: 宽高比 (16:9, 9:16, 1:1)
        auto_wait: 是否自动等待完成并下载
        save_dir: 保存目录
    
    Returns:
        dict: {success, data: {history_id, status}}
    
    示例:
        # 动作模仿
        omni_generate(client, 
            "@video_1的动作，一只猫在跳舞",
            [{"name": "video_1", "type": "video", "source": "/path/to/video.mp4"}])
        
        # 首帧+尾帧
        omni_generate(client,
            "@image_1作为首帧，@image_2作为尾帧，一只猫变成狗",
            [
                {"name": "image_1", "type": "image", "source": "/path/to/cat.jpg"},
                {"name": "image_2", "type": "image", "source": "/path/to/dog.jpg"},
            ])
        
        # 混合素材
        omni_generate(client,
            "@video_1的动作，@image_1作为风格参考，赛博朋克城市",
            [
                {"name": "video_1", "type": "video", "source": "/path/to/dance.mp4"},
                {"name": "image_1", "type": "image", "source": "/path/to/cyberpunk.jpg"},
            ])
    """
    # 验证模型
    if model not in OMNI_MODELS:
        return _make_result(False, error=f"不支持的模型: {model}，可用: {list(OMNI_MODELS.keys())}")
    
    model_cfg = OMNI_MODELS[model]
    
    # 验证时长
    duration = max(4, min(15, duration))
    duration_ms = duration * 1000
    
    # 验证比例
    valid_ratios = ["16:9", "9:16", "1:1"]
    if ratio not in valid_ratios:
        return _make_result(False, error=f"不支持的比例: {ratio}，可用: {valid_ratios}")
    
    # 验证素材
    if not materials:
        return _make_result(False, error="至少需要一个素材")
    
    # 上传素材并构建注册表
    material_registry = {}  # name -> {idx, type, ...}
    material_list = []
    material_types = []
    material_idx = 0
    
    for mat in materials:
        name = mat.get("name", "")
        mat_type = mat.get("type", "image")
        source = mat.get("source", "")
        
        if not name:
            return _make_result(False, error="素材必须指定name")
        if not source:
            return _make_result(False, error=f"素材{name}必须指定source")
        
        try:
            if mat_type == "image":
                # 上传图片
                if source.startswith("http"):
                    upload_result = upload_image_from_url(client, source)
                else:
                    with open(source, "rb") as f:
                        img_data = f.read()
                    upload_result = upload_image_from_buffer(client, img_data, f"{name}.jpg")
                
                if not upload_result.get("success"):
                    return _make_result(False, error=f"上传图片{name}失败: {upload_result.get('error')}")
                
                image_uri = upload_result["data"]["image_uri"]
                
                # 构建素材条目
                entry = _build_material_entry(
                    material_idx, "image",
                    image_uri=image_uri,
                    width=upload_result["data"].get("width", 0),
                    height=upload_result["data"].get("height", 0),
                    format="jpg",
                )
                material_list.append(entry)
                material_types.append(MATERIAL_TYPE_IMAGE)
                
                # 注册到注册表
                material_registry[name] = {
                    "idx": material_idx,
                    "type": "image",
                    "image_uri": image_uri,
                }
                
            elif mat_type == "video":
                # 上传视频（需要先上传到获取vid）
                # TODO: 视频上传功能需要实现
                return _make_result(False, error="视频素材上传暂未实现，请使用图片素材")
            
            else:
                return _make_result(False, error=f"不支持的素材类型: {mat_type}")
            
            material_idx += 1
            
        except Exception as e:
            return _make_result(False, error=f"处理素材{name}失败: {str(e)}")
    
    # 解析prompt中的@引用
    meta_list = _parse_omni_prompt(prompt, material_registry)
    
    # 构建draft
    draft_content = _build_omni_draft(
        prompt=prompt,
        model_req_key=model_cfg["model_req_key"],
        ratio=ratio,
        duration_ms=duration_ms,
        material_list=material_list,
        meta_list=meta_list,
    )
    
    # 构建video_task_extra
    submit_id = client.get_submit_id()
    submit_group_id = str(uuid.uuid4())
    
    scene_option = {
        "type": "video",
        "scene": "BasicVideoGenerateButton",
        "modelReqKey": model_cfg["model_req_key"],
        "videoDuration": duration,
        "materialTypes": material_types,
        "reportParams": {
            "enterSource": "generate",
            "vipSource": "generate",
            "extraVipFunctionKey": model_cfg["model_req_key"],
            "useVipFunctionDetailsReporterHoc": True,
        },
    }
    
    video_task_extra = json.dumps({
        "isDefaultSeed": 1,
        "originSubmitId": submit_id,
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
        "functionMode": "omni_reference",
        "sceneOptions": json.dumps([scene_option]),
        "batchNumber": 1,
        "submitGroupId": submit_group_id,
        "hasRejectedAudit": 0,
    }, ensure_ascii=False)
    
    # 更新draft中的video_task_extra
    draft_content["component_list"][0]["abilities"]["gen_video"]["video_task_extra"] = video_task_extra
    
    # 构建metrics_extra
    metrics_extra = json.dumps({
        "isDefaultSeed": 1,
        "originSubmitId": submit_id,
        "isRegenerate": False,
        "enterFrom": "click",
        "position": "page_bottom_box",
        "functionMode": "omni_reference",
        "sceneOptions": json.dumps([scene_option]),
    }, ensure_ascii=False)
    
    # 构建commerce_info
    commerce_info = {
        "amount": 5,
        "benefit_type": model_cfg["benefit_type"],
        "resource_id": "generate_video",
        "resource_id_type": "str",
        "resource_sub_type": "aigc",
    }
    
    # 构建请求体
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
    
    # 发送请求
    extra_params = {
        "da_version": "3.3.9",
        "os": "linux",
        "web_component_open_flag": "1",
        "commerce_with_input_video": "1",
        "web_version": "7.5.0",
        "aigc_features": "app_lip_sync",
    }
    
    r = client.signed_post("/mweb/v1/aigc_draft/generate", body, extra_params=extra_params)
    
    if r.get("ret") == "0":
        aigc = r.get("data", {}).get("aigc_data", {})
        history_id = aigc.get("history_id", "")
        
        result = {
            "success": True,
            "data": {
                "history_id": history_id,
                "submit_id": submit_id,
                "status": aigc.get("status", 20),
                "item_list": aigc.get("item_list", []),
            },
        }
        
        # 自动等待
        if auto_wait and history_id:
            from .tasks import wait_for_completion
            from .utils import auto_wait_and_download
            result = auto_wait_and_download(client, result, save_dir)
        
        return result
    else:
        return _make_result(False, error=r.get("errmsg", f"生成失败: ret={r.get('ret')}"))
