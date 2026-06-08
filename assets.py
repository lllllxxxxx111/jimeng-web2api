
#!/usr/bin/env python3
"""
即梦资产管理模块
列出历史资产、获取下载URL、列出全部作品
"""

__all__ = ['list_assets', 'get_download_urls', 'list_workspaces']

from .client import _make_result
import json

# asset_type映射
ASSET_TYPE_MAP = {
    "image": [1, 10],
    "video": [2, 5, 7, 8, 9, 10],
    "canvas": [3],
    "character": [4],
    "video_gen": [6],
    "all": [1, 2, 5, 7, 8, 9, 10],
}


def list_workspaces(client):
    """
    获取用户全部作品列表（含网页端、Agent端、API端所有生成记录）

    Returns:
        dict: {success, data: {workspaces: [{workspace_id, name, cover_image, create_time}]}}
    """
    r = client.signed_post("/mweb/v1/workspace/list", {})
    if r.get("ret") == "0":
        data = r.get("data", {})
        return _make_result(True, data=data)
    else:
        return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def list_assets(client, asset_type=None, offset=0, count=20, only_favorited=False):
    """
    列出用户的创作资产

    Args:
        client: JimengClient实例
        asset_type: str类型名("image"/"video"/"all") 或 list类型ID
        offset: 分页偏移（时间戳）
        count: 返回数量（最大48）
        only_favorited: 仅收藏

    Returns:
        dict: {success, data: {asset_list, has_more, next_offset}}
    """
    if isinstance(asset_type, list):
        type_list = asset_type
    elif isinstance(asset_type, str) and asset_type in ASSET_TYPE_MAP:
        type_list = ASSET_TYPE_MAP[asset_type]
    else:
        type_list = ASSET_TYPE_MAP["all"]

    body = {
        "offset": offset,
        "count": min(count, 48),
        "direction": 1,
        "mode": "workbench",
        "option": {
            "only_favorited": only_favorited,
            "with_task_status": [50, 45],
            "end_time_stamp": 0,
        },
        "asset_type_list": type_list,
    }

    r = client.signed_post("/mweb/v1/get_asset_list", body)

    if r.get("ret") == "0":
        data = r.get("data", {})
        return _make_result(True, data=data)
    else:
        return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def _extract_agent_images(mapping):
    """
    从Agent会话mapping中提取history_id和用户提示

    Args:
        mapping: conversation_session.mapping 字典

    Returns:
        list: [{type, history_id, prompt}] 或 [{type, url, ...}]
    """
    results = []
    for mid, m in mapping.items():
        content = m.get("content", {})
        cp = content.get("content_parts", [])
        for p in cp:
            text = p.get("text", "")
            if not text or len(text) < 50:
                continue
            # Try to parse as JSON tool call result
            try:
                outer = json.loads(text)
                inner_str = outer.get("data", "{}")
                if isinstance(inner_str, str):
                    inner = json.loads(inner_str)
                else:
                    inner = inner_str
                if not inner or not isinstance(inner, dict):
                    continue
                inner_data = inner.get("data", {})
                contents = inner_data.get("contents", [])
                history_id = inner_data.get("history_id", "")
                if history_id and contents:
                    results.append({
                        "type": "history_id",
                        "history_id": history_id,
                    })
            except (json.JSONDecodeError, TypeError, KeyError):
                continue
    return results


def get_download_urls(asset):
    """
    从资产中提取下载URL，支持type=1(图片)、type=2(视频)、type=10(Agent会话)

    Args:
        asset: 单个资产对象（asset_list中的元素）

    Returns:
        list: [{type, url, resolution, format}]
    """
    urls = []
    asset_type = asset.get("type", 0)

    # type=10: Agent会话 — 从conversation mapping中提取图片
    if asset_type == 10:
        acs = asset.get("agent_conversation_session", {})
        cs = acs.get("conversation_session", {})
        mapping = cs.get("mapping", {})
        if mapping:
            urls = _extract_agent_images(mapping)
        return urls

    # type=1: 图片资产
    image = asset.get("image", {})
    for item in image.get("item_list", []):
        ca = item.get("common_attr", {})
        video = item.get("video", {})

        # 图片URL
        cover_map = ca.get("cover_url_map", {})
        for res, url in cover_map.items():
            urls.append({
                "type": "image",
                "url": url,
                "resolution": res,
                "format": "webp",
            })

        # 原始封面图
        if ca.get("cover_url"):
            urls.append({
                "type": "image",
                "url": ca["cover_url"],
                "resolution": "original",
                "format": "jpeg",
            })

        # 视频URL
        tv = video.get("transcoded_video", {})
        for quality, info in tv.items():
            if info.get("video_url"):
                urls.append({
                    "type": "video",
                    "url": info["video_url"],
                    "resolution": info.get("definition", quality),
                    "format": info.get("format", "mp4"),
                    "size": info.get("size", 0),
                })

    return urls
