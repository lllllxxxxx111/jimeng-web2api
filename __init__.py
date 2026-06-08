#!/usr/bin/env python3
"""
即梦API Python客户端库 v1.4.0
即梦 (Jimeng/Dreamina) AI创作平台逆向API封装

用法:
    from jimeng_client import JimengClient
    from jimeng_client import text_to_image, text_to_video, generate_speech
    from jimeng_client import generate_lipsync, detect_face
    from jimeng_client import omni_generate, action_mimic
    from jimeng_client import get_oauth_url, check_session_valid
"""

__version__ = "1.6.0"

# 配置
from .config import BASE_URL, AID

# Session/Cookie管理
from .session import load_session, save_session, save_cookies, load_cookies, build_cookie_header

# 设备指纹
from .fingerprint import generate_fingerprint

# 签名算法
from .sign import generate_sign, build_security_headers, build_common_params, _make_result, ERROR_CODES

# 核心客户端
from .client import JimengClient

# 图片生成
from .images import text_to_image, image_to_image, IMAGE_MODELS

# 视频生成
from .videos import text_to_video, image_to_video, VIDEO_MODELS

# 全能引用模式（动作模仿、多素材混合）
from .omni import omni_generate, OMNI_MODELS

# 动作模仿
from .action_mimic import action_mimic

# TTS配音
from .tts import generate_speech, find_voice, get_voice_list, VOICE_LIST

# 数字人lipSync
from .lipsync import generate_lipsync, detect_face, build_lipsync_draft, LIPSYNC_MODELS

# 资产管理
from .assets import list_assets, get_download_urls

# 任务管理
from .tasks import get_status, get_queue_info, cancel, wait_for_completion

# 文件上传
from .upload import (
    upload_image, upload_audio, upload_image_from_url, upload_image_from_buffer,
    upload_video, upload_video_from_url, upload_video_from_buffer,
)

# 短视频去水印解析
from .video_parser import parse_video as parse_video_url, detect_platform, PLATFORM_PARSERS

# 积分查询
from .credit import get_credit, get_credit_history
from .explore import get_explore_feed

# 登录管理
from .login import get_oauth_url, save_qrcode_image, check_session_valid, get_login_instructions

__all__ = [
    "__version__",
    # 配置
    "BASE_URL", "AID",
    # Session/Cookie
    "load_session", "save_session", "save_cookies", "load_cookies", "build_cookie_header",
    # 指纹
    "generate_fingerprint",
    # 签名
    "generate_sign", "build_security_headers", "build_common_params", "_make_result", "ERROR_CODES",
    # 客户端
    "JimengClient",
    # 图片
    "text_to_image", "image_to_image", "IMAGE_MODELS",
    # 视频
    "text_to_video", "image_to_video", "VIDEO_MODELS",
    # 全能引用
    "omni_generate", "OMNI_MODELS",
    # 动作模仿
    "action_mimic",
    # TTS
    "generate_speech", "find_voice", "get_voice_list", "VOICE_LIST",
    # 数字人
    "generate_lipsync", "detect_face", "build_lipsync_draft", "LIPSYNC_MODELS",
    # 资产
    "list_assets", "get_download_urls",
    # 任务
    "get_status", "get_queue_info", "cancel", "wait_for_completion",
    # 上传
    "upload_image", "upload_audio", "upload_image_from_url", "upload_image_from_buffer",
    "upload_video", "upload_video_from_url", "upload_video_from_buffer",
    # 短视频解析
    "parse_video_url", "detect_platform", "PLATFORM_PARSERS",
    # 登录
    "get_oauth_url", "save_qrcode_image", "check_session_valid", "get_login_instructions",
    # 积分
    "get_credit", "get_credit_history",
]
