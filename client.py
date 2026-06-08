#!/usr/bin/env python3
"""即梦API客户端类"""

import json
import gzip
import time
import urllib.request
import urllib.parse
import urllib.error

from .config import BASE_URL, AID, SSL_CTX
from .session import load_session, save_session, save_cookies, load_cookies, build_cookie_header
from .fingerprint import generate_fingerprint
from .sign import generate_sign, build_security_headers, build_common_params, _make_result, _is_retryable

__all__ = ['JimengClient']


class JimengClient:
    """即梦API客户端"""

    def __init__(self, session_id: str = "", base_url: str = BASE_URL,
                 auto_save: bool = True, max_retries: int = 2):
        """
        Args:
            session_id: 会话ID，为空则自动从 ~/.jimeng/config.json 加载
            base_url: API基础URL
            auto_save: 是否自动保存session到配置文件
            max_retries: 最大重试次数（仅对可重试错误生效）
        """
        # 加载cookies
        self._cookies = load_cookies()

        if not session_id:
            session_id = self._cookies.get("sessionid", "") or load_session()
        self.session_id = session_id
        self.base_url = base_url.rstrip("/")
        self.auto_save = auto_save
        self.max_retries = max_retries
        self._user_info = None

    def set_session_id(self, session_id: str):
        """设置session_id"""
        self.session_id = session_id
        self._user_info = None
        self._cookies["sessionid"] = session_id
        if self.auto_save and session_id:
            save_session(session_id)
            save_cookies({"sessionid": session_id})

    def set_cookies(self, cookies: dict):
        """
        设置完整Cookie集合（提升session持久性）

        Args:
            cookies: dict，如 {"sessionid": "xxx", "fpk1": "yyy", ...}
        """
        self._cookies.update(cookies)
        if "sessionid" in cookies:
            self.session_id = cookies["sessionid"]
        if self.auto_save:
            save_cookies(cookies)

    def switch_account(self, new_session_id: str = ""):
        """
        切换账号 — 自动更换设备指纹，降低风控风险

        相当于"在新设备上登录新账号"，会：
        1. 生成全新的设备指纹（fpk1/uifid/s_v_web_id等）
        2. 设置新的session_id
        3. 保存到配置文件

        Args:
            new_session_id: 新的session_id，为空则只刷新指纹

        Usage:
            client.switch_account("new_session_id")
            client.get_user_info()  # 验证新账号
        """
        # 生成新指纹
        new_fp = generate_fingerprint()
        self._cookies.update(new_fp)

        # 设置新session
        if new_session_id:
            self._cookies["sessionid"] = new_session_id
            self.session_id = new_session_id
            self._user_info = None

        # 保存
        if self.auto_save:
            save_cookies(self._cookies)
            if new_session_id:
                save_session(new_session_id)

        return {
            "success": True,
            "data": {
                "session_id": self.session_id,
                "fingerprint": {k: v[:20] + "..." for k, v in new_fp.items()},
            },
        }

    def get_fingerprint_info(self) -> dict:
        """
        查看当前设备指纹信息（用于调试）

        Returns:
            dict: 当前指纹摘要
        """
        fp_keys = ["fpk1", "uifid", "s_v_web_id", "x-web-secsdk-uid", "_tea_web_id"]
        return {
            "session_id": self.session_id[:20] + "..." if self.session_id else "(空)",
            "cookies_count": len(self._cookies),
            "fingerprints": {
                k: (self._cookies.get(k, "")[:30] + "..." if self._cookies.get(k) else "(未设置)")
                for k in fp_keys
            },
        }

    def _get_cookie_header(self) -> str:
        """构建Cookie请求头（完整Cookie集合）"""
        # 确保sessionid是最新的
        if self.session_id:
            self._cookies["sessionid"] = self.session_id
        return build_cookie_header(self._cookies)

    def _build_headers(self, uri: str, content_type: str = "application/json",
                       referer: str = "/ai-tool/generate") -> dict:
        """构建完整请求头（对齐浏览器请求）"""
        sign, device_time = generate_sign(uri)
        headers = {
            "Content-Type": content_type,
            "Cookie": self._get_cookie_header(),
            "Origin": self.base_url,
            "Referer": f"{self.base_url}{referer}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cache-control": "no-cache",
            "Pragma": "no-cache",
            "Priority": "u=1, i",
            "Lan": "zh-Hans",
            "Loc": "cn",
            "App-Sdk-Version": "48.0.0",
            "Sec-Ch-Ua": '"Google Chrome";v="142", "Chromium";v="142", "Not_A Brand";v="99"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }
        headers.update(build_security_headers(sign, device_time, referer))
        return headers

    def _read_response(self, resp) -> dict:
        """读取并解压响应"""
        raw = resp.read()
        if raw[:2] == b'\x1f\x8b':
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))

    def _do_request(self, req, timeout: int) -> dict:
        """执行请求，支持自动重试"""
        last_result = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)
                result = self._read_response(resp)
                # Session成功时自动保存cookies
                ret = str(result.get("ret", ""))
                if ret == "0" and self.auto_save and self.session_id:
                    save_session(self.session_id)
                    save_cookies(self._cookies)
                return result
            except urllib.error.HTTPError as e:
                raw = e.read()
                if raw[:2] == b'\x1f\x8b':
                    raw = gzip.decompress(raw)
                try:
                    result = json.loads(raw.decode("utf-8"))
                except Exception:
                    result = {"ret": str(e.code), "errmsg": f"HTTP {e.code}: {raw[:200]}"}
                # 检查是否可重试
                ret = str(result.get("ret", ""))
                if _is_retryable(ret) and attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    last_result = result
                    continue
                return result
            except Exception as e:
                result = {"ret": "-1", "errmsg": str(e)}
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    last_result = result
                    continue
                return result
        return last_result or {"ret": "-1", "errmsg": "max retries exceeded"}

    def signed_post(self, uri: str, body: dict, extra_params: dict = None,
                    extra_headers: dict = None, timeout: int = 120) -> dict:
        """
        带签名的POST请求
        uri: API路径，如 /mweb/v1/aigc_draft/generate
        body: 请求体dict
        extra_params: 额外查询参数
        extra_headers: 额外请求头
        """
        url = f"{self.base_url}{uri}"
        params = build_common_params(extra_params, self._cookies)
        full_url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"

        headers = self._build_headers(uri)
        if extra_headers:
            headers.update(extra_headers)

        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(full_url, data=data, headers=headers, method="POST")
        return self._do_request(req, timeout)

    def signed_post_stream(self, uri: str, body: dict, extra_params: dict = None,
                           extra_headers: dict = None, timeout: int = 300):
        """
        带签名的POST请求，返回原始urllib响应对象（用于SSE流式读取）
        调用方负责读取resp.read()或迭代resp
        """
        url = f"{self.base_url}{uri}"
        params = build_common_params(extra_params, self._cookies)
        full_url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"

        headers = self._build_headers(uri)
        headers["Accept"] = "text/event-stream"
        if extra_headers:
            headers.update(extra_headers)

        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(full_url, data=data, headers=headers, method="POST")
        return urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)

    def signed_get(self, uri: str, extra_params: dict = None,
                   extra_headers: dict = None, timeout: int = 30) -> dict:
        """带签名的GET请求"""
        url = f"{self.base_url}{uri}"
        params = build_common_params(extra_params, self._cookies)
        full_url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"

        headers = self._build_headers(uri)
        headers.pop("Content-Type", None)
        if extra_headers:
            headers.update(extra_headers)

        req = urllib.request.Request(full_url, headers=headers, method="GET")
        return self._do_request(req, timeout)

    def unsigned_post(self, path: str, data: dict, extra_params: dict = None,
                      extra_headers: dict = None, timeout: int = 30) -> dict:
        """无签名POST请求（用于ImageX等第三方API）"""
        params = f"aid={AID}&web_version=7.5.0&da_version=3.3.17&aigc_features=app_lip_sync"
        if extra_params:
            params += "&" + urllib.parse.urlencode(extra_params)
        url = f"{self.base_url}{path}?{params}"

        headers = {
            "Content-Type": "application/json",
            "Cookie": self._get_cookie_header(),
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/ai-tool/generate/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        if extra_headers:
            headers.update(extra_headers)

        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        return self._do_request(req, timeout)

    def get_user_info(self) -> dict:
        """获取当前用户信息"""
        r = self.signed_post("/mweb/v1/get_user_info", {})
        if r.get("ret") == "0":
            self._user_info = r.get("data", {})
            if self.auto_save:
                save_session(self.session_id, self._user_info)
            return _make_result(True, self._user_info)
        return _make_result(False, error=r.get("errmsg", "获取用户信息失败"))

    def get_submit_id(self) -> str:
        """生成提交ID（UUID格式）"""
        import uuid
        return str(uuid.uuid4())
