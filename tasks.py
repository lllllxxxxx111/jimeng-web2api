#!/usr/bin/env python3
"""
即梦任务管理模块
查询任务状态、队列信息、取消生成、智能轮询等待（含排队时间预估）
"""

__all__ = ['get_status', 'get_queue_info', 'cancel', 'wait_for_completion']

import time
import sys
from .client import _make_result


# 状态码映射（逆向自前端 + iptag源码）
STATUS_CODE_MAP = {
    10: 'success',       # 成功
    20: 'processing',    # 处理中
    30: 'failed',        # 失败
    42: 'post_processing',  # 后处理中
    45: 'finalizing',    # 最终处理
    50: 'completed',     # 已完成（待取结果）
}


def _normalize_status(raw_status) -> str:
    """将数字/字符串状态码统一转为小写字符串"""
    if isinstance(raw_status, int):
        return STATUS_CODE_MAP.get(raw_status, f'unknown_{raw_status}')
    return str(raw_status).lower().strip()


def get_status(client, history_id: str) -> dict:
    """
    查询任务状态

    Returns:
        dict: {success, data: {status, status_code, fail_code, item_list, assets, task}}
    """
    r = client.signed_post("/mweb/v1/get_history_by_ids", {
        "history_ids": [history_id],
        "image_info": {
            "width": 2048,
            "height": 2048,
            "format": "webp",
            "image_scene_list": [
                {"scene": "smart_crop", "width": 360, "height": 360, "uniq_key": "smart_crop-w:360-h:360", "format": "webp"},
                {"scene": "smart_crop", "width": 480, "height": 480, "uniq_key": "smart_crop-w:480-h:480", "format": "webp"},
                {"scene": "smart_crop", "width": 720, "height": 720, "uniq_key": "smart_crop-w:720-h:720", "format": "webp"},
                {"scene": "smart_crop", "width": 720, "height": 480, "uniq_key": "smart_crop-w:720-h:480", "format": "webp"},
            ],
        },
    })

    if r.get("ret") == "0":
        data = r.get("data", {})
        records = data.get(history_id, {})
        raw_status = records.get("status", "")
        status = _normalize_status(raw_status)
        item_list = records.get("item_list", [])
        task = records.get("task", {})

        # 提取视频/图片URL
        assets = []
        for item in item_list:
            asset = {}
            # 视频
            video = item.get("video", {})
            if video:
                tv = video.get("transcoded_video", {})
                origin = tv.get("origin", {})
                if origin.get("video_url"):
                    asset["video_url"] = origin["video_url"]
                cover = video.get("cover", {})
                if cover.get("image_url"):
                    asset["cover_url"] = cover["image_url"]

            # 图片 — 优先 large_images（高清），fallback image_url
            image = item.get("image", {})
            if image:
                large = image.get("large_images", [])
                if large:
                    asset["image_url"] = large[0].get("image_url", "")
                    asset["width"] = large[0].get("width", 0)
                    asset["height"] = large[0].get("height", 0)
                elif image.get("image_url"):
                    asset["image_url"] = image["image_url"]

            # cover_url（通用缩略图）
            common = item.get("common_attr", {})
            if common.get("cover_url") and "cover_url" not in asset:
                asset["cover_url"] = common["cover_url"]

            if asset:
                assets.append(asset)

        return _make_result(True, {
            "history_id": history_id,
            "status": status,
            "status_code": raw_status,
            "fail_code": records.get("fail_code", ""),
            "item_list": item_list,
            "assets": assets,
            "task": task,
        })
    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def get_queue_info(client, history_id: str) -> dict:
    """
    查询队列状态和预估时间

    Returns:
        dict: {success, data: {queue_status, estimated_time, position}}
    """
    r = client.signed_post("/mweb/v1/get_history_queue_info", {
        "history_ids": [history_id],
    })

    if r.get("ret") == "0":
        data = r.get("data", {})
        queue_data = data.get(history_id, {})
        return _make_result(True, {
            "history_id": history_id,
            "queue_status": queue_data.get("queue_status", ""),
            "estimated_time": queue_data.get("forecast_generate_cost", 0),
            "position": queue_data.get("queue_position", -1),
        })
    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def cancel(client, history_id: str) -> dict:
    """取消正在生成的任务"""
    r = client.signed_post("/mweb/v1/aigc_draft/cancel_generate", {
        "history_id": history_id,
    })

    if r.get("ret") == "0":
        return _make_result(True, {"history_id": history_id, "cancelled": True})
    return _make_result(False, error=f"ret={r.get('ret')}, {r.get('errmsg', '')}")


def _format_eta(seconds: int) -> str:
    """格式化预估时间"""
    if seconds <= 0:
        return "计算中..."
    if seconds < 60:
        return f"约{seconds}秒"
    minutes = seconds // 60
    secs = seconds % 60
    if secs:
        return f"约{minutes}分{secs}秒"
    return f"约{minutes}分钟"


def _get_smart_interval(status: str, base: float = 3.0) -> float:
    """
    根据状态码智能调整轮询间隔（逆向自iptag SmartPoller）

    processing(20)  → 标准间隔
    post_processing(42) → 稍长
    finalizing(45)  → 更长
    completed(50)   → 短间隔，快速检查
    """
    intervals = {
        'processing': base,
        'post_processing': base * 1.2,
        'finalizing': base * 1.5,
        'completed': base * 0.5,
        'success': 0,
        'failed': 0,
    }
    return intervals.get(status, base)


def _is_terminal(status: str) -> bool:
    """是否为终态（成功或失败）"""
    return status in ('success', 'completed', 'failed', 'cancelled', 'error')


def _is_success(status: str) -> bool:
    """是否为成功状态"""
    return status in ('success', 'completed')


def _default_progress(status: str, elapsed: float, queue_info: dict):
    """默认进度回调：打印到stderr"""
    eta = queue_info.get("estimated_time", 0)
    position = queue_info.get("position", -1)

    status_display = {
        'processing': '⏳ 生成中',
        'post_processing': '🔧 后处理中',
        'finalizing': '✨ 最终处理中',
        'completed': '✅ 已完成',
        'success': '✅ 成功',
    }.get(status, f'⏳ {status}')

    parts = [status_display]
    if position > 0:
        parts.append(f"排队第{position}位")
    if eta > 0:
        parts.append(f"预估{_format_eta(eta)}")
    parts.append(f"已等{elapsed:.0f}s")

    line = " | ".join(parts)
    sys.stderr.write(f"\r{line}    ")
    sys.stderr.flush()


def wait_for_completion(client, history_id: str, callback=None,
                        poll_interval: float = 3.0, max_wait: float = 600.0,
                        show_progress: bool = True) -> dict:
    """
    智能轮询等待任务完成

    特性：
    - 自动显示排队位置和预估时间
    - 根据状态码智能调整轮询间隔
    - 支持数字/字符串状态码
    - 进度条实时刷新

    Args:
        client: JimengClient实例
        history_id: 任务历史ID
        callback: 可选回调函数 callback(status, elapsed, queue_info)
        poll_interval: 基础轮询间隔（秒，默认3）
        max_wait: 最大等待时间（秒，默认600=10分钟）
        show_progress: 是否自动打印进度到stderr（默认True）

    Returns:
        dict: {success, data: {status, assets, elapsed, queue_info}}
    """
    start_time = time.time()
    last_eta = 0

    if callback is None and show_progress:
        callback = _default_progress

    while True:
        elapsed = time.time() - start_time
        if elapsed > max_wait:
            if show_progress:
                sys.stderr.write(f"\n⏰ 等待超时 ({max_wait}s)\n")
            return _make_result(False, error=f"等待超时 ({max_wait}s)")

        # 查询状态
        status_result = get_status(client, history_id)
        if not status_result["success"]:
            if show_progress:
                sys.stderr.write("\n")
            return status_result

        status = status_result["data"]["status"]

        # 获取队列信息（仅在排队/处理中时查询，减少请求）
        queue_info = {}
        if not _is_terminal(status):
            queue_result = get_queue_info(client, history_id)
            queue_info = queue_result.get("data", {}) if queue_result["success"] else {}
            eta = queue_info.get("estimated_time", 0)
            if eta > 0:
                last_eta = eta

        # 回调
        if callback:
            try:
                callback(status, elapsed, queue_info or {"estimated_time": last_eta})
            except Exception:
                pass

        # 检查终态
        if _is_success(status):
            if show_progress:
                sys.stderr.write(f"\r✅ 完成！耗时 {elapsed:.1f}s                    \n")
                sys.stderr.flush()
            return _make_result(True, {
                "history_id": history_id,
                "status": status,
                "status_code": status_result["data"].get("status_code"),
                "assets": status_result["data"]["assets"],
                "elapsed": round(elapsed, 1),
                "queue_info": {
                    "last_estimated_time": last_eta,
                },
            })
        elif status == 'failed':
            fail_code = status_result["data"].get("fail_code", "")
            if show_progress:
                sys.stderr.write(f"\r❌ 任务失败 (fail_code={fail_code})                    \n")
                sys.stderr.flush()
            return _make_result(False, error=f"任务失败: fail_code={fail_code}")

        # 智能间隔
        interval = _get_smart_interval(status, poll_interval)
        time.sleep(interval)
