
#!/usr/bin/env python3
"""
即梦反爬自动处理模块
自动获取和维护安全Cookie、msToken等
"""
__all__ = ['safe_request', 'RateLimiter', 'init_security_cookies', 'load_cookies', 'save_cookies', 'get_ms_token', 'build_safe_headers', 'auto_refresh_cookies']

import json, hashlib, time, urllib.request, urllib.parse, uuid, os

COOKIE_JAR_PATH = os.path.expanduser("~/.jimeng_cookies.json")

# 需要从浏览器获取的安全Cookie
SECURITY_COOKIES = ["s_v_web_id", "fpk1", "uifid", "x-web-secsdk-uid", "_tea_web_id"]

def load_cookies():
    """从本地加载Cookie"""
    if os.path.exists(COOKIE_JAR_PATH):
        with open(COOKIE_JAR_PATH) as f:
            return json.load(f)
    return {}

def save_cookies(cookies):
    """保存Cookie到本地"""
    with open(COOKIE_JAR_PATH, "w") as f:
        json.dump(cookies, f, indent=2)

def get_ms_token(session_id):
    """获取msToken（字节系WebID token）"""
    url = "https://mcs.zijieapi.com/webid"
    body = {"app_id": 513695, "url": "https://jimeng.jianying.com"}
    headers = {
        "Content-Type": "application/json",
        "Cookie": f"sessionid={session_id}",
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers=headers, method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        data = json.loads(resp.read().decode())
        return data.get("data", {}).get("web_id", "")
    except:
        return ""

def init_security_cookies(headless=True):
    """
    用Playwright获取安全Cookie（fpk1, uifid, s_v_web_id等）
    只需运行一次，Cookie会保存到本地
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"error": "需要安装playwright: pip install playwright && playwright install chromium"}

    cookies = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        ctx = browser.new_context()
        page = ctx.new_page()
        
        # 访问即梦首页，让安全SDK初始化
        page.goto("https://jimeng.jianying.com", wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(3000)
        
        # 提取所有Cookie
        for c in ctx.cookies():
            if c["name"] in SECURITY_COOKIES + ["sessionid", "_tea_web_id", "user_spaces_idc"]:
                cookies[c["name"]] = c["value"]
        
        browser.close()
    
    save_cookies(cookies)
    return cookies

def build_safe_headers(session_id, uri, cookies=None):
    """
    构建带完整安全信息的请求头
    包含Sign、安全Cookie、Referer等
    """
    if cookies is None:
        cookies = load_cookies()
    
    suffix = uri[-7:] if len(uri) >= 7 else uri
    ts = int(time.time())
    sign = hashlib.md5(f"9e2c|{suffix}|7|8.4.0|{ts}||11ac".encode()).hexdigest().lower()
    
    # 构建Cookie字符串
    cookie_parts = [f"sessionid={session_id}"]
    for name in SECURITY_COOKIES:
        if name in cookies:
            cookie_parts.append(f"{name}={cookies[name]}")
    
    headers = {
        "Content-Type": "application/json",
        "Cookie": "; ".join(cookie_parts),
        "Origin": "https://jimeng.jianying.com",
        "Referer": "https://jimeng.jianying.com/ai-tool/generate",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
        "Sign": sign,
        "Device-Time": str(ts),
        "Sign-Ver": "1",
        "Pf": "7",
        "Appvr": "8.4.0",
        "Tdid": "",
    }
    
    return headers

def auto_refresh_cookies(session_id):
    """
    自动检测并刷新过期的安全Cookie
    检查fpk1和uifid是否存在，不存在则重新获取
    """
    cookies = load_cookies()
    need_refresh = False
    
    for name in ["fpk1", "uifid", "s_v_web_id"]:
        if name not in cookies or not cookies[name]:
            need_refresh = True
            break
    
    if need_refresh:
        print("[反爬] 安全Cookie缺失，正在自动获取...")
        cookies = init_security_cookies(headless=True)
    
    return cookies

# 频率控制
class RateLimiter:
    """请求频率控制器"""
    def __init__(self, min_interval=2.0, burst_limit=5, burst_window=60):
        self.min_interval = min_interval  # 最小间隔（秒）
        self.burst_limit = burst_limit    # 窗口内最大请求数
        self.burst_window = burst_window  # 窗口大小（秒）
        self.last_request = 0
        self.request_times = []
    
    def wait(self):
        """等待到可以发送下一个请求"""
        now = time.time()
        
        # 1. 最小间隔
        elapsed = now - self.last_request
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        
        # 2. 窗口内频率限制
        self.request_times = [t for t in self.request_times if time.time() - t < self.burst_window]
        if len(self.request_times) >= self.burst_limit:
            wait_time = self.burst_window - (time.time() - self.request_times[0]) + 0.5
            if wait_time > 0:
                time.sleep(wait_time)
        
        self.last_request = time.time()
        self.request_times.append(self.last_request)

# 全局频率控制器
_limiter = RateLimiter(min_interval=2.0, burst_limit=10, burst_window=60)

def safe_request(url, body=None, session_id=None, method="POST", cookies=None):
    """
    带反爬保护的安全请求
    - 自动签名
    - 自动频率控制
    - 自动Cookie管理
    """
    _limiter.wait()
    
    uri = urllib.parse.urlparse(url).path
    if session_id is None:
        session_id = load_cookies().get("sessionid", "")
    if cookies is None:
        cookies = load_cookies()
    
    headers = build_safe_headers(session_id, uri, cookies)
    
    if body:
        data = json.dumps(body, ensure_ascii=False).encode()
    else:
        data = None
    
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        import gzip
        raw = resp.read()
        if raw[:2] == b'\x1f\x8b':
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ret": str(e.code), "errmsg": f"HTTP {e.code}"}

if __name__ == "__main__":
    # 快速测试
    cookies = load_cookies()
    print(f"已保存Cookie: {list(cookies.keys())}")
    
    if not cookies.get("fpk1"):
        print("安全Cookie未初始化，正在获取...")
        cookies = init_security_cookies(headless=True)
        print(f"获取到: {list(cookies.keys())}")
    else:
        print("安全Cookie已就绪")
