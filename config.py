#!/usr/bin/env python3
"""即梦API全局配置"""

import os
import ssl

# API基础URL
BASE_URL = "https://jimeng.jianying.com"

# 助手ID（逆向自浏览器）
AID = 513695

# 平台代码
PLATFORM_CODE = "7"

# 版本代码
VERSION_CODE = "8.4.0"

# 签名前缀/后缀（逆向自前端 interceptor）
SIGN_PREFIX = "9e2c"
SIGN_SUFFIX = "11ac"

# 默认Session
DEFAULT_SESSION_ID = ""

# 配置文件路径
CONFIG_DIR = os.path.expanduser("~/.jimeng")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

# SSL上下文（兼容性）
SSL_CTX = ssl.create_default_context()
