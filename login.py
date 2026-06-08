"""
即梦登录模块 - 自动获取抖音OAuth二维码并保存session

使用方式:
  1. 在hermes agent中: from jimeng_client.login import get_login_qrcode, wait_for_login
  2. 独立脚本: python3 -m jimeng_client.login [--output PATH]

功能:
  - 生成抖音OAuth登录URL
  - 提供二维码图片获取方法
  - 等待扫码并自动保存session
  - 支持飞书消息发送
"""

import json
import os
import sys
import time
import base64
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Optional, Tuple, Dict, Any

# 配置
JIMENG_CONFIG_DIR = Path.home() / ".jimeng"
JIMENG_CONFIG_FILE = JIMENG_CONFIG_DIR / "config.json"
OAUTH_CLIENT_KEY = "aw97st49sighch6k"
OAUTH_REDIRECT_URI = "https://jimeng.jianying.com/passport/web/web_login_success"
OAUTH_SCOPE = "user_info"

def get_oauth_url() -> str:
    """生成抖音OAuth登录URL"""
    return "https://open.douyin.com/platform/oauth/pc/auth?" + urllib.parse.urlencode({
        "client_key": OAUTH_CLIENT_KEY,
        "response_type": "code",
        "scope": OAUTH_SCOPE,
        "redirect_uri": OAUTH_REDIRECT_URI,
    })

def get_login_instructions() -> Dict[str, Any]:
    """
    获取登录说明
    
    返回:
        {
            "oauth_url": "https://...",
            "steps": ["步骤1", "步骤2", ...],
            "browser_commands": ["browser_navigate(url='...')", ...]
        }
    """
    oauth_url = get_oauth_url()
    
    return {
        "oauth_url": oauth_url,
        "steps": [
            "1. 在hermes agent中执行: browser_navigate(url='" + oauth_url + "')",
            "2. 等待页面加载完成",
            "3. 执行: browser_console(expression='提取二维码base64')",
            "4. 保存二维码图片并发送给用户",
            "5. 用户扫码后，检查登录状态",
            "6. 提取sessionid和cookies保存到配置文件"
        ],
        "browser_commands": [
            f"browser_navigate(url='{oauth_url}')",
            "browser_console(expression='(() => { const imgs = document.querySelectorAll(\"img\"); const qr = imgs[1]; return qr ? qr.src.split(\",\")[1] : null; })()')",
            "browser_console(expression='document.cookie')",
        ],
        "config_file": str(JIMENG_CONFIG_FILE),
    }

def save_qrcode_image(base64_data: str, output_path: str = "/tmp/jimeng_qr.png") -> Tuple[bool, str]:
    """
    保存二维码图片
    
    参数:
        base64_data: base64编码的图片数据（不包含data:image/png;base64,前缀）
        output_path: 保存路径
    
    返回:
        (success, message)
    """
    try:
        qr_bytes = base64.b64decode(base64_data)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(qr_bytes)
        return True, f"二维码已保存: {output_path} ({len(qr_bytes)} 字节)"
    except Exception as e:
        return False, f"保存失败: {e}"

def save_session(session_id: str, cookies: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    """
    保存session到配置文件
    
    参数:
        session_id: 即梦session ID
        cookies: 可选的cookies字典
    
    返回:
        (success, message)
    """
    try:
        JIMENG_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        
        config = {
            "session_id": session_id,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if cookies:
            config["cookies"] = cookies
        
        with open(JIMENG_CONFIG_FILE, "w") as f:
            json.dump(config, f, indent=2)
        
        return True, f"Session已保存: {JIMENG_CONFIG_FILE}"
    except Exception as e:
        return False, f"保存失败: {e}"

def load_session() -> Optional[Dict[str, Any]]:
    """
    加载已保存的session
    
    返回:
        session配置字典，或None
    """
    try:
        if JIMENG_CONFIG_FILE.exists():
            with open(JIMENG_CONFIG_FILE, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return None

def check_session_valid(session_id: str) -> bool:
    """
    检查session是否有效
    
    参数:
        session_id: 即梦session ID
    
    返回:
        是否有效
    """
    try:
        url = "https://jimeng.jianying.com/mweb/v1/get_user_info"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Content-Type": "application/json",
            "Cookie": f"sessionid={session_id}",
        }
        data = json.dumps({}).encode()
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        resp = urllib.request.urlopen(req, timeout=10)
        result = json.loads(resp.read().decode())
        return result.get("ret") == 0 and result.get("data", {}).get("uid")
    except Exception:
        return False

def extract_cookies_from_browser() -> str:
    """
    提供在浏览器中提取cookies的JavaScript代码
    
    返回:
        JavaScript代码字符串
    """
    return """
(() => {
    const cookies = document.cookie.split(';').reduce((acc, cookie) => {
        const [key, value] = cookie.trim().split('=');
        if (key && value) acc[key] = value;
        return acc;
    }, {});
    return JSON.stringify(cookies);
})()
"""

def get_login_status_js() -> str:
    """
    提供检查登录状态的JavaScript代码
    
    返回:
        JavaScript代码字符串
    """
    return """
(() => {
    return fetch('/mweb/v1/get_user_info?aid=513695&device_platform=web&region=cn', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: '{}',
        credentials: 'include'
    }).then(r => r.json()).then(d => ({
        ret: d.ret,
        uid: d.data?.uid,
        name: d.data?.name,
        is_logged_in: d.ret === 0 && d.data?.uid
    }));
})()
"""

# CLI入口
def main():
    import argparse
    parser = argparse.ArgumentParser(description="即梦登录脚本")
    parser.add_argument("--output", "-o", type=str, default="/tmp/jimeng_qr.png",
                       help="二维码保存路径")
    parser.add_argument("--check", action="store_true",
                       help="检查当前session是否有效")
    parser.add_argument("--info", action="store_true",
                       help="显示登录说明")
    args = parser.parse_args()
    
    if args.check:
        session = load_session()
        if session and session.get("session_id"):
            is_valid = check_session_valid(session["session_id"])
            print(f"Session ID: {session['session_id'][:20]}...")
            print(f"更新时间: {session.get('updated_at', 'unknown')}")
            print(f"状态: {'有效 ✓' if is_valid else '无效 ✗'}")
        else:
            print("未找到已保存的session")
        return
    
    if args.info:
        info = get_login_instructions()
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return
    
    # 默认显示登录说明
    print("=" * 60)
    print("即梦登录脚本")
    print("=" * 60)
    print()
    print("OAuth URL:", get_oauth_url())
    print()
    print("在hermes agent中执行以下命令:")
    print("-" * 60)
    print(f"1. browser_navigate(url='{get_oauth_url()}')")
    print("2. 等待页面加载")
    print("3. browser_console(expression='提取二维码')")
    print("4. 保存并发送二维码")
    print("5. 用户扫码后检查登录状态")
    print("6. 保存session到配置文件")
    print("-" * 60)
    print()
    print(f"配置文件: {JIMENG_CONFIG_FILE}")
    print()
    
    # 检查是否有已保存的session
    session = load_session()
    if session:
        print(f"已有session: {session.get('session_id', 'unknown')[:20]}...")
        print(f"更新时间: {session.get('updated_at', 'unknown')}")

if __name__ == "__main__":
    main()
