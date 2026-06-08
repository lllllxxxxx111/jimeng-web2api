#!/usr/bin/env python3
"""
即梦登录CLI - 获取抖音OAuth二维码并管理session

用法:
  python3 -m jimeng_client.login          # 显示登录说明
  python3 -m jimeng_client.login --check  # 检查当前session
  python3 -m jimeng_client.login --url    # 只输出OAuth URL
  python3 -m jimeng_client.login --qr     # 通过浏览器获取二维码并保存
"""

import json
import os
import sys
import time
import base64
import argparse
from pathlib import Path

# 添加父目录到path
sys.path.insert(0, str(Path(__file__).parent.parent))

from jimeng_client.login import (
    get_oauth_url,
    get_login_instructions,
    save_qrcode_image,
    save_session,
    load_session,
    check_session_valid,
)


def show_status():
    """显示当前session状态"""
    session = load_session()
    if not session:
        print("❌ 未找到已保存的session")
        print(f"   配置文件: ~/.jimeng/config.json")
        return
    
    session_id = session.get("session_id", "")
    updated = session.get("updated_at", "unknown")
    
    print(f"📋 当前session:")
    print(f"   ID: {session_id[:30]}..." if len(session_id) > 30 else f"   ID: {session_id}")
    print(f"   更新时间: {updated}")
    
    if session_id and session_id != "test_session_123":
        print(f"   验证中...", end="", flush=True)
        is_valid = check_session_valid(session_id)
        print(f"\r   状态: {'✅ 有效' if is_valid else '❌ 已过期'}")
    else:
        print(f"   状态: ⚠️ 测试数据")
    
    cookies = session.get("cookies")
    if cookies:
        print(f"   Cookies: {len(cookies)} 个")


def show_login():
    """显示登录说明"""
    url = get_oauth_url()
    
    print("=" * 60)
    print("即梦登录 - 抖音OAuth")
    print("=" * 60)
    print()
    print("📋 步骤:")
    print("  1. 在hermes agent中执行以下命令获取二维码:")
    print()
    print(f"     browser_navigate(url='{url}')")
    print()
    print("  2. 等待页面加载，提取二维码:")
    print()
    print("     browser_console(expression=`")
    print("       (() => {")
    print('         const imgs = document.querySelectorAll("img");')
    print("         const qr = imgs[1];")
    print('         return qr ? qr.src.split(",")[1] : null;')
    print("       })()")
    print("     `)")
    print()
    print("  3. 保存二维码并发送给用户扫码")
    print()
    print("  4. 扫码后检查登录状态:")
    print()
    print("     browser_console(expression=`")
    print("       fetch('/mweb/v1/get_user_info?aid=513695&device_platform=web', {")
    print('         method: "POST", headers: {"Content-Type":"application/json"},')
    print('         body: "{}", credentials: "include"')
    print("       }).then(r=>r.json())")
    print("     `)")
    print()
    print("  5. 登录成功后，提取cookies并保存session")
    print()
    print("-" * 60)
    print(f"🔗 OAuth URL: {url}")
    print(f"📁 配置文件: ~/.jimeng/config.json")
    print()


def main():
    parser = argparse.ArgumentParser(description="即梦登录CLI")
    parser.add_argument("--check", action="store_true", help="检查当前session状态")
    parser.add_argument("--url", action="store_true", help="只输出OAuth URL")
    parser.add_argument("--json", action="store_true", help="输出JSON格式的登录信息")
    args = parser.parse_args()
    
    if args.url:
        print(get_oauth_url())
        return
    
    if args.json:
        info = get_login_instructions()
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return
    
    show_status()
    print()
    show_login()


if __name__ == "__main__":
    main()
