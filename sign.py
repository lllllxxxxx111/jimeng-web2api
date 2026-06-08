#!/usr/bin/env python3
"""即梦API签名算法"""

import hashlib
import time
import urllib.parse

from .config import AID, PLATFORM_CODE, VERSION_CODE, SIGN_PREFIX, SIGN_SUFFIX

__all__ = ['generate_sign', 'build_security_headers', 'build_common_params', '_make_result', 'ERROR_CODES', '_is_retryable']


def generate_sign(uri: str) -> tuple:
    """
    生成MD5签名 — 逆向自前端 interceptor
    返回 (sign, device_time)
    """
    pathname = urllib.parse.urlparse(uri).path
    suffix = pathname[-7:] if len(pathname) >= 7 else pathname
    device_time = int(time.time())
    sign_str = f"{SIGN_PREFIX}|{suffix}|{PLATFORM_CODE}|{VERSION_CODE}|{device_time}||{SIGN_SUFFIX}"
    sign = hashlib.md5(sign_str.encode()).hexdigest().lower()
    return sign, device_time


def build_security_headers(sign: str, device_time: int, referer: str = "/ai-tool/generate") -> dict:
    """构建安全请求头"""
    return {
        "Sign": sign,
        "Device-Time": str(device_time),
        "Sign-Ver": "1",
        "Pf": PLATFORM_CODE,
        "Appvr": VERSION_CODE,
        "Tdid": "",
    }


def build_common_params(extra: dict = None, cookies: dict = None) -> dict:
    """构建通用查询参数"""
    params = {
        "aid": AID,
        "device_platform": "web",
        "region": "cn",
    }
    # webId 必须与 _tea_web_id cookie 匹配（浏览器行为）
    if cookies:
        web_id = cookies.get("_tea_web_id", "")
        if web_id:
            params["webId"] = web_id
    if extra:
        params.update(extra)
    return params


def _make_result(success: bool, data=None, error: str = "") -> dict:
    """统一返回格式"""
    result = {"success": success}
    if success:
        result["data"] = data
    else:
        result["error"] = error
    return result


# ============ 错误码定义 ============

ERROR_CODES = {
    "0": "成功",
    "1000": "参数错误",
    "1001": "频率限制，请稍后重试",
    "1002": "draft_content格式错误",
    "1003": "积分不足",
    "1015": "Session过期，请重新登录",
    "1016": "无权限",
    "2000": "服务端错误",
}

# 可重试的错误码
RETRYABLE_CODES = {"1001", "2000", "-1"}


def _is_retryable(ret_code: str) -> bool:
    """判断是否可重试"""
    return ret_code in RETRYABLE_CODES
