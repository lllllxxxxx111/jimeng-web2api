
#!/usr/bin/env python3
"""
即梦首页数据抓取模块
即梦首页内容通过客户端React渲染，非SSR。
方案1: 浏览器DOM提取（推荐，通过React fiber tree）
方案2: 提供浏览器端JS代码供Playwright/Puppeteer使用
"""
__all__ = ['get_extract_js', 'parse_browser_data', 'download_image', 'download_items']

import json, os, urllib.request, ssl
from .client import BASE_URL, _make_result

SSL_CTX = ssl.create_default_context()

# === 浏览器端JS提取代码 ===
EXTRACT_FEED_JS = """
(() => {
  const items = [];
  const els = document.querySelectorAll('[class*="feed-item"], [class*="card"], [class*="waterfall"]');
  for (const el of els) {
    const fiberKey = Object.keys(el).find(k => k.startsWith('__reactFiber'));
    if (!fiberKey) continue;
    let fiber = el[fiberKey], depth = 0;
    while (fiber && depth < 8) {
      const props = fiber.memoizedProps || {};
      const data = props.data || props.item || props.cardData;
      if (data && (data.key || data.id) && (data.coverUrl || data.cover_url)) {
        items.push({
          key: data.key || data.id,
          type: data.type || 'image',
          cover_url: data.coverUrl || data.cover_url || '',
          cover_url_map: data.coverUrlMap || data.cover_url_map || {},
          author: {
            username: (data.author || {}).username || '',
            avatar: (data.author || {}).avatar || '',
          },
          statistic: {
            favorite_count: (data.statistic || {}).favoriteCount || 0,
          },
        });
        break;
      }
      fiber = fiber.return;
      depth++;
    }
  }
  // 去重
  const seen = new Set();
  const unique = items.filter(i => { if (seen.has(i.key)) return false; seen.add(i.key); return true; });
  return JSON.stringify({success: true, data: {items: unique, item_count: unique.length}});
})()
"""


def get_extract_js():
    """获取用于浏览器中提取feed数据的JS代码"""
    return EXTRACT_FEED_JS


def parse_browser_data(raw_json):
    """解析浏览器JS执行返回的数据"""
    try:
        data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
        if isinstance(data, dict) and data.get("success"):
            return data
        return _make_result(False, error="Invalid format")
    except json.JSONDecodeError as e:
        return _make_result(False, error=f"JSON error: {e}")


def download_image(url, save_path, timeout=60):
    """下载图片到本地"""
    if not url:
        return _make_result(False, error="Empty URL")
    headers = {
        "User-Agent": "Mozilla/5.0 Chrome/142.0.0.0",
        "Referer": BASE_URL,
    }
    try:
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        req = urllib.request.Request(url, headers=headers)
        resp = urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)
        with open(save_path, "wb") as f:
            f.write(resp.read())
        return _make_result(True, {"path": save_path})
    except Exception as e:
        return _make_result(False, error=str(e))


def download_items(items, save_dir, resolution="720"):
    """
    批量下载作品图片
    items: list of item dicts (from parse_browser_data)
    save_dir: 保存目录
    resolution: 分辨率 (360/480/720/1080)
    """
    downloaded, failed = [], []
    for item in items:
        cover_map = item.get("cover_url_map", {})
        url = cover_map.get(resolution, item.get("cover_url", ""))
        if not url:
            failed.append({"key": item.get("key"), "error": "No URL"})
            continue
        ext = "webp" if "webp" in url else "jpg"
        path = os.path.join(save_dir, f"{item.get('key', len(downloaded))}.{ext}")
        r = download_image(url, path)
        if r["success"]:
            downloaded.append({"key": item.get("key"), "path": path})
        else:
            failed.append({"key": item.get("key"), "error": r.get("error", "")})
    return _make_result(True, {"downloaded": downloaded, "failed": failed})
