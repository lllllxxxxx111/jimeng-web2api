#!/usr/bin/env python3
"""即梦API Session/Cookie管理"""

import json
import time
import os

from .config import CONFIG_DIR, CONFIG_FILE

__all__ = ['load_session', 'save_session', 'save_cookies', 'load_cookies', 'build_cookie_header']


# ============ 配置文件读写 ============

def _load_config() -> dict:
    """从 ~/.jimeng/config.json 加载配置"""
    try:
        with open(CONFIG_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_config(config: dict):
    """保存配置到 ~/.jimeng/config.json"""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


# ============ Session持久化 ============

def load_session() -> str:
    """从配置文件加载session_id"""
    config = _load_config()
    return config.get("session_id", "")


def save_session(session_id: str, user_info: dict = None):
    """保存session_id到配置文件"""
    config = _load_config()
    config["session_id"] = session_id
    config["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if user_info:
        config["user_id"] = user_info.get("uid", "")
        config["user_name"] = user_info.get("name", "")
    _save_config(config)


# ============ Cookie管理 ============

# 即梦反爬关键Cookie（浏览器长时间不掉线的秘密）
IMPORTANT_COOKIES = [
    "sessionid",           # 主认证Cookie（httpOnly）
    "sessionid_ss",        # 服务端session
    "sid_guard",           # session守卫
    "sid_tt",              # TikTok session
    "uid_tt",              # 用户ID
    "uid_tt_ss",           # 用户ID服务端
    "passport_csrf_token", # CSRF令牌
    "s_v_web_id",          # 验证ID（反爬）
    "fpk1",                # 指纹Key（设备指纹）
    "uifid",               # 设备指纹ID
    "uifid_temp",          # 临时设备指纹
    "x-web-secsdk-uid",    # 安全SDK UID
    "_tea_web_id",         # 设备ID
]


def save_cookies(cookies: dict):
    """
    保存完整Cookie集合到配置文件

    Args:
        cookies: dict，键值对形式的Cookie
    """
    config = _load_config()
    existing = config.get("cookies", {})
    existing.update(cookies)
    config["cookies"] = existing
    config["cookies_updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    # 如果有sessionid，同步更新
    if "sessionid" in cookies:
        config["session_id"] = cookies["sessionid"]
    _save_config(config)


def load_cookies() -> dict:
    """
    从配置文件加载完整Cookie集合

    Returns:
        dict: Cookie键值对
    """
    config = _load_config()
    cookies = config.get("cookies", {})
    # 兼容旧配置：如果没有cookies字段但有session_id
    if not cookies and config.get("session_id"):
        cookies = {"sessionid": config["session_id"]}
    return cookies


def build_cookie_header(cookies: dict) -> str:
    """
    将Cookie dict转为请求头字符串

    Args:
        cookies: Cookie键值对

    Returns:
        str: "key1=val1; key2=val2; ..."
    """
    return "; ".join(f"{k}={v}" for k, v in cookies.items() if v)
