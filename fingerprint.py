#!/usr/bin/env python3
"""即梦API设备指纹生成（换号防风控）"""

import hashlib
import uuid
import random

__all__ = ['generate_fingerprint']


def generate_fingerprint() -> dict:
    """
    生成一套全新的设备指纹Cookie
    换号时调用，相当于"换一台设备"

    Returns:
        dict: 包含 fpk1, uifid, uifid_temp, s_v_web_id, x-web-secsdk-uid, _tea_web_id
    """
    return {
        "fpk1": _gen_fpk1(),
        "uifid": _gen_uifid(),
        "uifid_temp": _gen_uifid_temp(),
        "s_v_web_id": _gen_s_v_web_id(),
        "x-web-secsdk-uid": _gen_secsdk_uid(),
        "_tea_web_id": _gen_tea_web_id(),
    }


def _gen_fpk1() -> str:
    """生成fpk1指纹（64字符hex）"""
    return hashlib.sha256(uuid.uuid4().bytes).hexdigest()


def _gen_uifid() -> str:
    """生成uifid指纹（~350字符hex）"""
    parts = [hashlib.sha256(uuid.uuid4().bytes).hexdigest() for _ in range(6)]
    suffix = ''.join(random.choices('0123456789abcdef', k=2))
    return ''.join(parts) + "0002c" + suffix


def _gen_uifid_temp() -> str:
    """生成uifid_temp指纹（比uifid短，~200字符hex）"""
    parts = [hashlib.sha256(uuid.uuid4().bytes).hexdigest() for _ in range(4)]
    suffix = ''.join(random.choices('0123456789abcdef', k=2))
    return ''.join(parts) + "0002" + suffix


def _gen_s_v_web_id() -> str:
    """生成s_v_web_id验证ID"""
    parts = []
    for length in [8, 8, 4, 4, 4, 12]:
        parts.append(''.join(random.choices('0123456789abcdef', k=length)))
    return f"verify_{parts[0]}_{parts[1]}_{parts[2]}_{parts[3]}_{parts[4]}_{parts[5]}"


def _gen_secsdk_uid() -> str:
    """生成x-web-secsdk-uid（UUID格式）"""
    return str(uuid.uuid4())


def _gen_tea_web_id() -> str:
    """生成_tea_web_id（19位数字）"""
    return str(random.randint(7000000000000000000, 7999999999999999999))
