#!/usr/bin/env python3
"""
即梦 Web 控制台 — jimeng_client Web UI
Professional-grade single-file web interface mimicking jimeng.jianying.com aesthetic.

用法: python3 web_server.py [--port 8899] [--host 0.0.0.0]
"""

import json
import os
import sys
import time
import gzip
import tempfile
import argparse
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, urlencode
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from datetime import datetime, timezone, timedelta

# 添加父目录到 path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jimeng_client.client import JimengClient
from jimeng_client.images import text_to_image, image_to_image, IMAGE_MODELS, VALID_RATIOS
from jimeng_client.videos import text_to_video, image_to_video, VIDEO_MODELS
from jimeng_client.tasks import get_status, cancel, get_queue_info
from jimeng_client.credit import get_credit, get_credit_history
from jimeng_client.tts import generate_speech, VOICE_LIST
from jimeng_client.omni import omni_generate, OMNI_MODELS
from jimeng_client.action_mimic import action_mimic
from jimeng_client.upload import upload_image_from_buffer, upload_video_from_buffer
from jimeng_client.assets import list_assets, get_download_urls, list_workspaces
from jimeng_client.explore import get_explore_feed
from jimeng_client.lipsync import generate_lipsync, detect_face, generate_tts_audio, build_lipsync_draft, LIPSYNC_MODELS
from jimeng_client.video_parser import parse_video as parse_video_url, PLATFORM_PARSERS as VP_PLATFORMS

BJT = timezone(timedelta(hours=8))

# ============================================================
# Feature: Server start time for uptime tracking
# ============================================================
_SERVER_START_TIME = time.time()

# ============================================================
# Feature: Authentication (JIMENG_AUTH_TOKEN env var)
# ============================================================
AUTH_TOKEN = os.environ.get('JIMENG_AUTH_TOKEN', '').strip()

# ============================================================
# Feature: Webhook notifications (JIMENG_WEBHOOK_URL env var)
# ============================================================
WEBHOOK_URL = os.environ.get('JIMENG_WEBHOOK_URL', '').strip()
_webhook_notified = set()  # track history_ids already notified

# ============================================================
# Local Task Store (replaces broken jimeng query_content_list API)
# ============================================================
TASKS_FILE = os.path.expanduser("~/.jimeng/web_tasks.json")
AUDIO_DIR = os.path.expanduser("~/.jimeng/web_audio")
CREDIT_FILE = os.path.expanduser("~/.jimeng/credit_history.json")
AGENT_CONV_FILE = os.path.expanduser("~/.jimeng/agent_conversations.json")
COVER_CACHE_FILE = os.path.expanduser("~/.jimeng/cover_cache.json")

# ============================================================
# Server-side in-memory cache (eliminates redundant API calls)
# ============================================================
_server_cache = {}

def _get_cached(key, ttl=30):
    """Return cached data if still fresh (within ttl seconds), else None."""
    entry = _server_cache.get(key)
    if entry and (time.time() - entry['ts'] < ttl):
        return entry['data']
    return None

def _set_cached(key, data):
    """Store data in server cache with current timestamp."""
    _server_cache[key] = {'data': data, 'ts': time.time()}

# ============================================================
# In-memory cover cache (avoid repeated disk reads)
# ============================================================
_cover_cache_mem = None
_cover_cache_dirty = False
_cover_cache_last_write = 0
COVER_CACHE_WRITE_INTERVAL = 60  # seconds

def _flush_cover_cache():
    """Write cover cache to disk if dirty and enough time has passed."""
    global _cover_cache_dirty, _cover_cache_last_write
    if _cover_cache_mem is not None and _cover_cache_dirty:
        now = time.time()
        if now - _cover_cache_last_write >= COVER_CACHE_WRITE_INTERVAL:
            _save_cover_cache(_cover_cache_mem)
            _cover_cache_dirty = False
            _cover_cache_last_write = now

# Credit cost per operation (estimated based on jimeng pricing)
CREDIT_COSTS = {
    'image': {'high_aes_general_v50': 2, 'high_aes_general_v50p': 4, 'high_aes_general_v40': 2, 'high_aes_general_v40p': 4, 'high_aes_general_v30': 2, 'default': 2},
    'video': {'seedance2.0fast': 5, 'seedance2.0': 10, 'seedance1.5': 5, 'seedance1.5pro': 10, 'wanx2.1fast': 5, 'wanx2.1': 10, 'wanx2.1pro': 10, 'default': 5},
    'speech': {'default': 1},
    'mimic': {'seedance2.0fast': 5, 'seedance2.0': 10, 'default': 5},
    'lipsync': {'default': 5},
    'omni': {'seedance2.0fast': 5, 'seedance2.0': 10, 'default': 5},
}

def _load_tasks():
    try:
        if os.path.exists(TASKS_FILE):
            with open(TASKS_FILE, 'r') as f:
                return json.load(f)
    except Exception:
        pass
    return []

def _save_tasks(tasks):
    os.makedirs(os.path.dirname(TASKS_FILE), exist_ok=True)
    with open(TASKS_FILE, 'w') as f:
        json.dump(tasks[:200], f, ensure_ascii=False, indent=1)  # keep last 200

def _load_cover_cache():
    global _cover_cache_mem
    if _cover_cache_mem is not None:
        return _cover_cache_mem
    try:
        if os.path.exists(COVER_CACHE_FILE):
            with open(COVER_CACHE_FILE, 'r') as f:
                _cover_cache_mem = json.load(f)
                return _cover_cache_mem
    except Exception:
        pass
    _cover_cache_mem = {}
    return _cover_cache_mem

def _save_cover_cache(cache):
    os.makedirs(os.path.dirname(COVER_CACHE_FILE), exist_ok=True)
    with open(COVER_CACHE_FILE, 'w') as f:
        json.dump(cache, f, ensure_ascii=False)

def _load_credit_history():
    try:
        if os.path.exists(CREDIT_FILE):
            with open(CREDIT_FILE, 'r') as f:
                return json.load(f)
    except Exception:
        pass
    return []

def _save_credit_history(records):
    os.makedirs(os.path.dirname(CREDIT_FILE), exist_ok=True)
    with open(CREDIT_FILE, 'w') as f:
        json.dump(records[:500], f, ensure_ascii=False, indent=1)

def _load_agent_conversations():
    """加载Agent对话历史列表"""
    try:
        if os.path.exists(AGENT_CONV_FILE):
            with open(AGENT_CONV_FILE, 'r') as f:
                return json.load(f)
    except Exception:
        pass
    return []

def _save_agent_conversations(convs):
    """保存Agent对话历史列表（最多50条）"""
    os.makedirs(os.path.dirname(AGENT_CONV_FILE), exist_ok=True)
    with open(AGENT_CONV_FILE, 'w') as f:
        json.dump(convs[:50], f, ensure_ascii=False, indent=1)

def _get_agent_conv_dir():
    """Agent对话详情存储目录"""
    d = os.path.expanduser("~/.jimeng/agent_convs")
    os.makedirs(d, exist_ok=True)
    return d

def _add_credit_record(task_type, model, history_id, prompt='', status='pending'):
    costs = CREDIT_COSTS.get(task_type, CREDIT_COSTS['image'])
    cost = costs.get(model, costs.get('default', 2))
    records = _load_credit_history()
    records.insert(0, {
        'id': '{}_{}'.format(history_id, int(time.time())),
        'history_id': history_id,
        'type': task_type,
        'model': model,
        'cost': cost,
        'status': status,
        'prompt': prompt[:100],
        'timestamp': time.time(),
    })
    _save_credit_history(records)
    return cost

def _update_credit_status(history_id, new_status):
    """Update credit record status when task completes/fails/cancels."""
    try:
        records = _load_credit_history()
        for cr in records:
            if cr.get('history_id') == history_id and cr.get('status') == 'pending':
                if new_status in ('completed', 'success'):
                    cr['status'] = 'completed'
                elif new_status in ('cancelled', 'failed'):
                    cr['status'] = 'refunded'
                break
        _save_credit_history(records)
    except Exception:
        pass

def _add_task(history_id, task_type, prompt, model, status='processing', status_code=20, assets=None):
    tasks = _load_tasks()
    # Deduplicate
    tasks = [t for t in tasks if t.get('history_id') != history_id]
    tasks.insert(0, {
        'history_id': history_id,
        'type': task_type,
        'prompt': prompt[:200],
        'model': model,
        'status': status,
        'status_code': status_code,
        'created_at': time.time(),
        'assets': assets or [],
    })
    _save_tasks(tasks)

# ============================================================
# HTML — single-page app
# ============================================================

def build_html():
    """Build the complete single-page HTML application."""
    # Serialize model data for injection into JS
    image_models = {}
    for k, v in IMAGE_MODELS.items():
        image_models[k] = v if isinstance(v, str) else v.get("name", k)

    video_models = {}
    for k, v in VIDEO_MODELS.items():
        video_models[k] = v.get("name", k) if isinstance(v, dict) else (v if isinstance(v, str) else k)

    omni_models = {}
    for k, v in OMNI_MODELS.items():
        omni_models[k] = v.get("name", k) if isinstance(v, dict) else (v if isinstance(v, str) else k)

    lipsync_models = {}
    for k, v in LIPSYNC_MODELS.items():
        lipsync_models[k] = v.get("name", k) if isinstance(v, dict) else (v if isinstance(v, str) else k)

    voices = []
    for v in VOICE_LIST[:60]:
        voices.append({
            "id": v.get("id", ""),
            "name": v.get("name", ""),
            "gender": v.get("tags", {}).get("gender", ""),
        })

    image_models_json = json.dumps(image_models, ensure_ascii=False)
    video_models_json = json.dumps(video_models, ensure_ascii=False)
    omni_models_json = json.dumps(omni_models, ensure_ascii=False)
    lipsync_models_json = json.dumps(lipsync_models, ensure_ascii=False)
    voices_json = json.dumps(voices, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>即梦控制台</title>
<style>
/* ============================================================
   CSS Variables & Reset
   ============================================================ */
:root {{
  --primary: #00c8ff;
  --primary-dark: #00a5d6;
  --primary-light: #e6f9ff;
  --primary-gradient: linear-gradient(135deg, #00c8ff 0%, #0090ff 100%);
  --bg: #f5f7fa;
  --bg-white: #ffffff;
  --surface: #ffffff;
  --surface-hover: #f8f9fb;
  --border: #e8ecf0;
  --border-light: #f0f2f5;
  --text: #1a1a2e;
  --text-secondary: #6b7280;
  --text-muted: #9ca3af;
  --success: #10b981;
  --success-light: #ecfdf5;
  --warning: #f59e0b;
  --warning-light: #fffbeb;
  --error: #ef4444;
  --error-light: #fef2f2;
  --shadow-sm: 0 1px 3px rgba(0,0,0,0.04);
  --shadow-md: 0 2px 12px rgba(0,0,0,0.06);
  --shadow-lg: 0 8px 30px rgba(0,0,0,0.08);
  --shadow-xl: 0 20px 60px rgba(0,0,0,0.1);
  --radius-sm: 8px;
  --radius-md: 12px;
  --radius-lg: 16px;
  --radius-xl: 20px;
  --radius-full: 9999px;
  --sidebar-w: 72px;
  --sidebar-expanded: 200px;
  --transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
  --font: system-ui, -apple-system, 'PingFang SC', 'Noto Sans SC', 'Microsoft YaHei', sans-serif;
}}

*, *::before, *::after {{ margin: 0; padding: 0; box-sizing: border-box; }}
html {{ font-size: 14px; -webkit-font-smoothing: antialiased; }}
body {{
  font-family: var(--font);
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
  overflow: hidden;
  height: 100vh;
}}
a {{ color: var(--primary); text-decoration: none; }}
img {{ max-width: 100%; display: block; }}

/* Scrollbar */
::-webkit-scrollbar {{ width: 6px; height: 6px; }}
::-webkit-scrollbar-track {{ background: transparent; }}
::-webkit-scrollbar-thumb {{ background: #d1d5db; border-radius: 3px; }}
::-webkit-scrollbar-thumb:hover {{ background: #9ca3af; }}

/* ============================================================
   Layout
   ============================================================ */
.app {{
  display: flex;
  height: 100vh;
  overflow: hidden;
}}

/* Sidebar */
.sidebar {{
  width: var(--sidebar-w);
  min-width: var(--sidebar-w);
  background: var(--bg-white);
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 16px 0;
  z-index: 100;
  transition: width 0.3s ease, min-width 0.3s ease;
}}
.sidebar-logo {{
  width: 40px;
  height: 40px;
  border-radius: var(--radius-md);
  background: var(--primary-gradient);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  color: white;
  font-weight: 700;
  margin-bottom: 24px;
  flex-shrink: 0;
  cursor: default;
  letter-spacing: -1px;
}}

.sidebar-nav {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  width: 100%;
  padding: 0 10px;
}}
.nav-item {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 12px 8px;
  border-radius: var(--radius-md);
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-muted);
  position: relative;
  user-select: none;
}}
.nav-item:hover {{
  background: var(--surface-hover);
  color: var(--text-secondary);
}}
.nav-item.active {{
  background: var(--primary-light);
  color: var(--primary);
}}
.nav-item.active::before {{
  content: '';
  position: absolute;
  left: -10px;
  top: 50%;
  transform: translateY(-50%);
  width: 3px;
  height: 20px;
  background: var(--primary);
  border-radius: 0 2px 2px 0;
}}
.nav-icon {{
  font-size: 20px;
  line-height: 1;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
}}
.nav-label {{
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}}
.nav-badge {{
  position: absolute;
  top: 6px;
  right: 8px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  background: var(--error);
  color: white;
  border-radius: 8px;
  font-size: 10px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  line-height: 1;
}}

/* Main content */
.main {{
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}}

/* Header bar */
.header-bar {{
  height: 56px;
  min-height: 56px;
  background: var(--bg-white);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  padding: 0 24px;
  gap: 16px;
}}
.header-title {{
  font-size: 16px;
  font-weight: 600;
  color: var(--text);
}}
.header-subtitle {{
  font-size: 12px;
  color: var(--text-muted);
  margin-left: 4px;
}}
.header-spacer {{ flex: 1; }}
.header-credit {{
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: var(--radius-full);
  background: linear-gradient(135deg, #fff3e0 0%, #ffe0b2 100%);
  color: #e65100;
  font-size: 12px;
  font-weight: 500;
  transition: var(--transition);
}}
.credit-icon {{
  font-size: 14px;
}}
.header-queue {{
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 14px;
  border-radius: var(--radius-full);
  background: var(--primary-light);
  color: var(--primary);
  font-size: 12px;
  font-weight: 500;
  transition: var(--transition);
}}
.header-queue .dot {{
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--primary);
  animation: pulse 2s infinite;
}}
@keyframes pulse {{
  0%, 100% {{ opacity: 1; }}
  50% {{ opacity: 0.4; }}
}}

/* Content area */
.content {{
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
}}

/* ============================================================
   Page Panels
   ============================================================ */
.page {{
  display: none;
  height: 100%;
  opacity: 0;
  transition: opacity 0.2s ease;
}}
.page.active {{
  display: flex;
  flex-direction: column;
  opacity: 1;
}}

/* ============================================================
   Generate Page
   ============================================================ */
.gen-page {{
  display: none;
  flex-direction: column;
  height: 100%;
}}
.gen-page.active {{
  display: flex;
}}

.gen-center {{
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 20px 24px;
  gap: 16px;
  overflow-y: auto;
}}

.gen-brand {{
  text-align: center;
  margin-bottom: 4px;
}}
.gen-brand h1 {{
  font-size: 22px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.5px;
}}
.gen-brand p {{ display: none; }}

/* Type tabs — segmented control with description */
.gen-type-tabs {{
  display: flex;
  gap: 4px;
  background: var(--bg);
  padding: 4px;
  border-radius: var(--radius-full);
  border: 1px solid var(--border);
}}
.gen-type-tab {{
  padding: 6px 14px;
  border-radius: var(--radius-full);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-secondary);
  white-space: nowrap;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}}
.gen-type-tab:hover {{ color: var(--text); background: rgba(255,255,255,0.6); }}
.gen-type-tab.active {{
  background: var(--bg-white);
  color: var(--text);
  box-shadow: var(--shadow-sm);
  font-weight: 600;
}}
.gen-type-desc {{
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
  min-height: 18px;
  transition: var(--transition);
}}

/* Video parser pills */
.vp-platform-pill {{
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 14px;
  border-radius: 20px;
  border: 1px solid var(--border);
  background: var(--bg-white);
  color: var(--text-muted);
  font-size: 13px;
  cursor: pointer;
  transition: var(--transition);
  user-select: none;
}}
.vp-platform-pill:hover {{
  border-color: var(--primary);
  color: var(--primary);
}}
.vp-platform-pill.active {{
  background: var(--primary);
  color: #fff;
  border-color: var(--primary);
  font-weight: 500;
}}
.vp-result-card {{
  display: flex;
  gap: 16px;
  margin-bottom: 16px;
}}
.vp-result-cover {{
  width: 180px;
  min-width: 180px;
  height: 120px;
  border-radius: 10px;
  object-fit: cover;
  background: var(--border);
}}
.vp-result-info {{
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.vp-result-title {{
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}}
.vp-result-meta {{
  font-size: 13px;
  color: var(--text-muted);
}}
.vp-result-actions {{
  display: flex;
  gap: 8px;
  margin-top: auto;
}}
.vp-btn {{
  padding: 8px 20px;
  border-radius: 8px;
  border: none;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
}}
.vp-btn-primary {{
  background: var(--primary);
  color: #fff;
}}
.vp-btn-primary:hover {{ opacity: 0.9; }}
.vp-btn-secondary {{
  background: var(--bg);
  color: var(--text);
  border: 1px solid var(--border);
}}
.vp-btn-secondary:hover {{ background: var(--border); }}
.vp-history-item {{
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--bg);
  border: 1px solid var(--border);
  cursor: pointer;
  transition: var(--transition);
}}
.vp-history-item:hover {{ border-color: var(--primary); }}
.vp-history-thumb {{
  width: 48px;
  height: 48px;
  border-radius: 8px;
  object-fit: cover;
  background: var(--border);
}}
.vp-history-info {{
  flex: 1;
  min-width: 0;
}}
.vp-history-title {{
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.vp-history-platform {{
  font-size: 11px;
  color: var(--text-muted);
}}

/* Prompt area */
.prompt-container {{
  width: 100%;
  max-width: 680px;
}}
.prompt-box {{
  background: var(--bg-white);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 12px;
  transition: var(--transition);
  box-shadow: var(--shadow-sm);
  position: relative;
}}
.prompt-box:focus-within {{
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(0,200,255,0.1), var(--shadow-md);
}}
.prompt-box textarea {{
  width: 100%;
  border: none;
  outline: none;
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.5;
  background: transparent;
  color: var(--text);
  min-height: 60px;
  max-height: 150px;
  max-height: 200px;
}}
.prompt-box textarea::placeholder {{
  color: var(--text-muted);
}}
.prompt-actions {{
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--border-light);
}}
.prompt-upload-btn {{
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: 1.5px solid var(--border);
  background: var(--bg);
  color: var(--text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  transition: var(--transition);
  flex-shrink: 0;
}}
.prompt-upload-btn:hover {{
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-light);
}}
.prompt-spacer {{ flex: 1; }}
.prompt-submit {{
  width: 40px;
  height: 40px;
  border-radius: 50%;
  border: none;
  background: var(--primary-gradient);
  color: white;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  transition: var(--transition);
  flex-shrink: 0;
  box-shadow: 0 2px 10px rgba(0,200,255,0.3);
}}
.prompt-submit:hover {{
  transform: scale(1.05);
  box-shadow: 0 4px 16px rgba(0,200,255,0.4);
}}
.prompt-submit:disabled {{
  opacity: 0.5;
  cursor: not-allowed;
  transform: none;
}}
.prompt-char-count {{
  font-size: 11px;
  color: var(--text-muted);
  margin-right: 4px;
}}

/* Image preview strip */
.image-preview-strip {{
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}}
.image-preview-item {{
  position: relative;
  width: 64px;
  height: 64px;
  border-radius: var(--radius-sm);
  overflow: hidden;
  border: 2px solid var(--border);
}}
.image-preview-item img {{
  width: 100%;
  height: 100%;
  object-fit: cover;
}}
.image-preview-remove {{
  position: absolute;
  top: -4px;
  right: -4px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--error);
  color: white;
  border: none;
  cursor: pointer;
  font-size: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  line-height: 1;
}}

/* Options — drawer style inside prompt box */
.gen-options {{ display: none; }}
.prompt-options {{ display: none; }}

.opt-toggle {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 0;
  border-top: 1px solid var(--border);
  margin-top: 8px;
  cursor: pointer;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}}
.opt-toggle:hover .opt-toggle-icon {{ color: var(--primary); }}
.opt-summary {{
  font-size: 12px;
  color: var(--text-secondary);
  font-weight: 500;
}}
.opt-toggle-icon {{
  font-size: 10px;
  color: var(--text-muted);
  transition: transform 0.2s;
}}
.opt-toggle-icon.expanded {{ transform: rotate(180deg); }}

.opt-drawer {{
  display: none;
  flex-direction: column;
  gap: 10px;
  padding: 10px 0 4px;
  animation: slideDown 0.2s ease;
}}
.opt-drawer.show {{ display: flex; }}

@keyframes slideDown {{
  from {{ opacity: 0; max-height: 0; }}
  to {{ opacity: 1; max-height: 500px; }}
}}

.opt-section {{
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}}
.opt-section-label {{
  font-size: 11px;
  font-weight: 500;
  color: var(--text-secondary);
  flex-shrink: 0;
  width: 32px;
  text-align: right;
}}

/* Model cards — horizontal scroll with quality tags */
.model-scroll-wrap {{
  flex: 1;
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 4px;
}}
.model-scroll {{
  display: flex;
  gap: 8px;
  padding: 2px;
}}
.model-card {{
  min-width: 80px;
  padding: 4px 8px;
  border: 1.5px solid var(--border);
  border-radius: var(--radius-md);
  cursor: pointer;
  transition: var(--transition);
  background: var(--bg-white);
  flex-shrink: 0;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
  position: relative;
  overflow: hidden;
}}
.model-card:hover {{ border-color: var(--primary); background: var(--primary-light); }}
.model-card.active {{
  border-color: var(--primary);
  background: var(--primary-light);
  box-shadow: 0 0 0 2px rgba(0,200,255,0.15);
}}
.model-card .mc-name {{
  font-size: 12px;
  font-weight: 600;
  color: var(--text);
  white-space: nowrap;
}}
.model-card .mc-tag {{
  font-size: 10px;
  color: var(--text-muted);
  margin-top: 1px;
  display: none;
}}
.model-card .mc-quality {{
  position: absolute;
  top: 6px;
  right: 6px;
  font-size: 9px;
  padding: 1px 5px;
  border-radius: 3px;
  font-weight: 600;
  letter-spacing: 0.3px;
}}
.mc-quality.hd {{ background: #e8f5e9; color: #2e7d32; }}
.mc-quality.fast {{ background: #fff3e0; color: #e65100; }}
.mc-quality.pro {{ background: #e3f2fd; color: #1565c0; }}
.mc-quality.standard {{ background: #f3e5f5; color: #7b1fa2; }}

/* Ratio pills — with visual preview */
.ratio-pills {{
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}}
.ratio-pill {{
  padding: 3px 8px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  font-size: 10px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-secondary);
  background: var(--bg-white);
  user-select: none;
  display: flex;
  align-items: center;
  gap: 6px;
  -webkit-tap-highlight-color: transparent;
}}
.ratio-pill:hover {{ border-color: var(--primary); color: var(--primary); }}
.ratio-pill.active {{
  border-color: var(--primary);
  background: var(--primary-light);
  color: var(--primary);
}}
.ratio-pill .ratio-preview {{
  width: 14px;
  height: 14px;
  border: 1.5px solid currentColor;
  border-radius: 2px;
  flex-shrink: 0;
}}
/* Preset chips for duration / num images */
.preset-chips {{
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}}
.preset-chip {{
  padding: 3px 8px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  font-size: 10px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-secondary);
  background: var(--bg-white);
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}}
.preset-chip:hover {{ border-color: var(--primary); color: var(--primary); }}
.preset-chip.active {{
  border-color: var(--primary);
  background: var(--primary-light);
  color: var(--primary);
}}
.preset-chip .chip-unit {{
  font-size: 10px;
  color: var(--text-muted);
  margin-left: 2px;
}}

/* Small input for duration, num_images etc. */
.small-input {{
  width: 80px;
  padding: 6px 10px;
  border: 1.5px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  font-family: var(--font);
  background: var(--bg-white);
  color: var(--text);
  outline: none;
  transition: var(--transition);
}}
.small-input:focus {{ border-color: var(--primary); }}

/* Voice pills — with gender icons */
.voice-pills {{
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  max-height: 100px;
  overflow-y: auto;
}}
.voice-pill {{
  padding: 5px 12px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  font-size: 12px;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-secondary);
  background: var(--bg-white);
  user-select: none;
  display: flex;
  align-items: center;
  gap: 4px;
  -webkit-tap-highlight-color: transparent;
}}
.voice-pill:hover {{ border-color: var(--primary); color: var(--primary); }}
.voice-pill.active {{
  border-color: var(--primary);
  background: var(--primary-light);
  color: var(--primary);
}}
.voice-pill .vp-gender {{
  font-size: 12px;
}}
}}

/* ============================================================
   Tasks Page
   ============================================================ */
.tasks-page {{
  padding: 24px;
  overflow-y: auto;
}}
.tasks-header {{
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}}
.tasks-header h2 {{ font-size: 18px; font-weight: 600; }}
.refresh-btn {{
  padding: 6px 16px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  background: var(--bg-white);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
  display: flex;
  align-items: center;
  gap: 6px;
}}
.refresh-btn:hover {{ border-color: var(--primary); color: var(--primary); }}

.task-grid {{
  display: grid;
  gap: 12px;
}}
.task-card {{
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 16px 20px;
  display: flex;
  align-items: center;
  gap: 16px;
  transition: var(--transition);
  cursor: default;
}}
.task-card:hover {{ box-shadow: var(--shadow-md); }}
.task-thumb {{
  width: 56px;
  height: 56px;
  border-radius: var(--radius-sm);
  background: var(--bg);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  flex-shrink: 0;
  font-size: 22px;
}}
.task-thumb img {{
  width: 100%;
  height: 100%;
  object-fit: cover;
}}
.task-info {{ flex: 1; min-width: 0; }}
.task-prompt {{
  font-size: 13px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.task-meta {{
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-muted);
}}
.task-actions {{
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}}

/* Status badge */
.badge {{
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 10px;
  border-radius: var(--radius-full);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}}
.badge-success {{ background: var(--success-light); color: var(--success); }}
.badge-warning {{ background: var(--warning-light); color: var(--warning); }}
.badge-error {{ background: var(--error-light); color: var(--error); }}
.badge-info {{ background: var(--primary-light); color: var(--primary); }}
.badge .badge-dot {{
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
}}

.btn-xs {{
  padding: 4px 12px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  background: var(--bg-white);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  transition: var(--transition);
}}
.btn-xs:hover {{ border-color: var(--error); color: var(--error); }}

/* Task detail modal */
.task-detail-overlay {{
  display: none;
  position: fixed;
  top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(0,0,0,0.5);
  backdrop-filter: blur(4px);
  z-index: 1000;
  align-items: center;
  justify-content: center;
}}
.task-detail-overlay.show {{ display: flex; }}
.task-detail-modal {{
  background: var(--bg-white);
  border-radius: var(--radius-xl);
  padding: 24px;
  max-width: 640px;
  width: 90%;
  max-height: 80vh;
  overflow-y: auto;
  box-shadow: var(--shadow-xl);
}}
.task-detail-header {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}}
.task-detail-header h3 {{ font-size: 16px; font-weight: 600; }}
.modal-close {{
  width: 32px;
  height: 32px;
  border-radius: 50%;
  border: none;
  background: var(--bg);
  color: var(--text-secondary);
  cursor: pointer;
  font-size: 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: var(--transition);
}}
.modal-close:hover {{ background: var(--error-light); color: var(--error); }}
.task-detail-assets {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 12px;
  margin-top: 16px;
}}
.task-detail-asset {{
  border-radius: var(--radius-md);
  overflow: hidden;
  border: 1px solid var(--border);
  background: var(--bg);
  cursor: pointer;
  transition: var(--transition);
}}
.task-detail-asset:hover {{ box-shadow: var(--shadow-md); }}
.task-detail-asset img,
.task-detail-asset video {{
  width: 100%;
  display: block;
}}

/* ============================================================
   Assets Page
   ============================================================ */
.assets-page {{
  padding: 24px;
  overflow-y: auto;
}}
.assets-header {{
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}}
.assets-header h2 {{ font-size: 18px; font-weight: 600; }}
.assets-stats {{
  display: flex;
  gap: 16px;
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--bg);
  border-radius: var(--radius-md);
}}
.stat-item {{
  font-size: 13px;
  color: var(--text-secondary);
}}
.stat-item b {{
  color: var(--primary);
  font-weight: 600;
}}
.assets-filter {{
  display: flex;
  gap: 6px;
  margin-left: auto;
}}
.filter-pill {{
  padding: 5px 14px;
  border-radius: var(--radius-full);
  border: 1.5px solid var(--border);
  background: var(--bg-white);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text-secondary);
}}
.filter-pill:hover {{ border-color: var(--primary); }}
.filter-pill.active {{
  background: var(--primary);
  color: white;
  border-color: var(--primary);
}}

.assets-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 16px;
}}
.asset-card {{
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  cursor: pointer;
  transition: var(--transition);
}}
.asset-card:hover {{ box-shadow: var(--shadow-md); transform: translateY(-2px); }}
.asset-media {{
  width: 100%;
  aspect-ratio: 1;
  background: var(--bg);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  position: relative;
}}
.asset-media img,
.asset-media video {{
  width: 100%;
  height: 100%;
  object-fit: cover;
}}
.asset-media .play-icon {{
  position: absolute;
  width: 40px;
  height: 40px;
  border-radius: 50%;
  background: rgba(0,0,0,0.5);
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
}}
.asset-footer {{
  padding: 10px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}}
.asset-footer .af-id {{
  font-size: 12px;
  color: var(--text-muted);
  font-family: monospace;
}}
.asset-footer .af-type {{
  font-size: 11px;
  font-weight: 600;
  color: var(--primary);
  background: var(--primary-light);
  padding: 2px 8px;
  border-radius: var(--radius-full);
}}

/* ============================================================
   Agent Mode
   ============================================================ */
.agent-page {{
  height: 100%;
  display: flex;
}}
.agent-wrap {{
  display: flex;
  flex-direction: column;
  height: 100%;
  width: 100%;
  max-width: 780px;
  padding: 0 24px;
}}
.agent-messages {{
  flex: 1;
  overflow-y: auto;
  padding: 24px 0;
  display: flex;
  flex-direction: column;
  gap: 20px;
  scroll-behavior: smooth;
}}
/* Welcome */
.agent-welcome {{
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 60px 0 40px;
  text-align: center;
}}
.agent-welcome-icon {{
  width: 72px;
  height: 72px;
  border-radius: 20px;
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 50%, #a855f7 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 36px;
  margin-bottom: 20px;
  box-shadow: 0 8px 32px rgba(99,102,241,0.25);
}}
.agent-welcome-title {{
  font-size: 22px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 8px;
}}
.agent-welcome-desc {{
  font-size: 14px;
  color: var(--text-muted);
  margin-bottom: 32px;
  line-height: 1.6;
}}
.agent-suggestions {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  width: 100%;
  max-width: 480px;
}}
.agent-suggest-btn {{
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 18px;
  font-size: 14px;
  cursor: pointer;
  transition: all 0.2s;
  color: var(--text-primary);
  text-align: left;
  display: flex;
  align-items: center;
  gap: 10px;
}}
.agent-suggest-btn:hover {{
  border-color: var(--primary);
  background: var(--primary-light);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(99,102,241,0.15);
}}
.agent-suggest-btn .suggest-icon {{
  font-size: 20px;
  flex-shrink: 0;
}}
.agent-suggest-btn .suggest-text {{
  font-size: 13px;
  line-height: 1.4;
}}
/* Chat messages */
.agent-msg {{
  display: flex;
  gap: 12px;
  animation: agentMsgIn 0.3s ease;
}}
@keyframes agentMsgIn {{
  from {{ opacity: 0; transform: translateY(8px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}
.agent-msg.user {{
  flex-direction: row-reverse;
}}
.agent-avatar {{
  width: 36px;
  height: 36px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  flex-shrink: 0;
  margin-top: 2px;
}}
.agent-msg.user .agent-avatar {{
  background: var(--primary);
  color: white;
}}
.agent-msg.assistant .agent-avatar {{
  background: linear-gradient(135deg, #6366f1, #a855f7);
  color: white;
}}
.agent-bubble {{
  max-width: 85%;
  padding: 14px 18px;
  border-radius: 16px;
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
}}
.agent-msg.user .agent-bubble {{
  background: var(--primary);
  color: white;
  border-bottom-right-radius: 4px;
}}
.agent-msg.assistant .agent-bubble {{
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-bottom-left-radius: 4px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.04);
}}
/* Reasoning block */
.agent-reasoning {{
  background: linear-gradient(135deg, #f0edff 0%, #e8f4fd 100%);
  border: 1px solid #d4cffa;
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 12px;
  font-size: 13px;
  color: #5b5b8d;
  line-height: 1.7;
  max-height: 200px;
  overflow-y: auto;
}}
.agent-reasoning-header {{
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  user-select: none;
  margin-bottom: 8px;
  font-size: 13px;
  color: #7c6ff0;
  font-weight: 600;
}}
.agent-reasoning-body {{
  white-space: pre-wrap;
}}
/* Tool call */
.agent-tool-call {{
  background: #eef4ff;
  border: 1px solid #d4e4ff;
  border-radius: 10px;
  padding: 10px 14px;
  margin: 8px 0;
  font-size: 13px;
  color: #3b82f6;
  display: flex;
  align-items: center;
  gap: 8px;
}}
.agent-tool-call .tool-icon {{
  font-size: 16px;
}}
.agent-tool-call .tool-name {{
  font-weight: 600;
}}
/* Images grid */
.agent-images {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
  margin-top: 12px;
}}
.agent-images img {{
  width: 100%;
  border-radius: 12px;
  cursor: pointer;
  transition: all 0.2s;
  box-shadow: 0 2px 8px rgba(0,0,0,0.1);
}}
.agent-images img:hover {{
  transform: scale(1.02);
  box-shadow: 0 4px 16px rgba(0,0,0,0.15);
}}
/* Summary badge */
.agent-summary {{
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  color: white;
  padding: 10px 16px;
  border-radius: 10px;
  margin-top: 10px;
  font-size: 13px;
  font-weight: 500;
}}
/* Resolving indicator */
.agent-resolving {{
  color: var(--text-muted);
  font-size: 13px;
  padding: 8px 0;
  display: flex;
  align-items: center;
  gap: 8px;
}}
/* Typing indicator */
.agent-typing {{
  display: inline-flex;
  gap: 4px;
  padding: 4px 0;
}}
.agent-typing span {{
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--primary);
  animation: agentBlink 1.4s infinite both;
}}
.agent-typing span:nth-child(2) {{ animation-delay: 0.2s; }}
.agent-typing span:nth-child(3) {{ animation-delay: 0.4s; }}
@keyframes agentBlink {{
  0%,80%,100% {{ opacity: 0.2; }}
  40% {{ opacity: 1; }}
}}
/* Input area */
.agent-input-area {{
  display: flex;
  gap: 12px;
  padding: 16px 0 24px;
  align-items: flex-end;
}}
.agent-input-area textarea {{
  flex: 1;
  resize: none;
  border: 1.5px solid var(--border);
  border-radius: 16px;
  padding: 14px 20px;
  font-size: 14px;
  font-family: inherit;
  outline: none;
  transition: border-color 0.2s, box-shadow 0.2s;
  background: var(--bg-white);
  min-height: 48px;
  max-height: 120px;
  line-height: 1.5;
}}
.agent-input-area textarea:focus {{
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99,102,241,0.1);
}}
.agent-send-btn {{
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: var(--primary);
  color: white;
  border: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
  flex-shrink: 0;
  font-size: 18px;
}}
.agent-send-btn:hover {{
  transform: scale(1.05);
  box-shadow: 0 4px 16px rgba(99,102,241,0.3);
}}
.agent-send-btn:disabled {{
  opacity: 0.5;
  cursor: not-allowed;
  transform: none;
}}
/* Agent Sidebar */
.agent-sidebar {{
  width: 260px;
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  background: var(--bg-light);
  flex-shrink: 0;
}}
.agent-sidebar-header {{
  padding: 16px;
  border-bottom: 1px solid var(--border);
}}
.agent-history-btn {{
  display: none;
  position: absolute;
  top: 8px;
  right: 8px;
  width: 36px;
  height: 36px;
  border: none;
  background: var(--bg);
  border-radius: 10px;
  cursor: pointer;
  font-size: 18px;
  align-items: center;
  justify-content: center;
  z-index: 10;
  color: var(--text-secondary);
}}
.agent-history-btn:hover {{ background: var(--border); }}
.agent-new-btn {{
  width: 100%;
  padding: 10px 16px;
  border: 1.5px dashed var(--primary);
  border-radius: 10px;
  background: transparent;
  color: var(--primary);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s;
  display: flex;
  align-items: center;
  gap: 8px;
  justify-content: center;
}}
.agent-new-btn:hover {{
  background: var(--primary-light);
  border-style: solid;
}}
.agent-conv-list {{
  flex: 1;
  overflow-y: auto;
  padding: 8px;
}}
.agent-conv-item {{
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.15s;
  margin-bottom: 2px;
  display: flex;
  align-items: center;
  gap: 10px;
}}
.agent-conv-item:hover {{ background: var(--bg-white); }}
.agent-conv-item.active {{ background: var(--primary-light); border-left: 3px solid var(--primary); }}
.agent-conv-item .conv-icon {{ font-size: 16px; flex-shrink: 0; }}
.agent-conv-item .conv-title {{
  font-size: 13px;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1;
}}
.agent-conv-item .conv-time {{
  font-size: 11px;
  color: var(--text-muted);
  flex-shrink: 0;
}}
.agent-conv-empty {{
  text-align: center;
  padding: 40px 16px;
  color: var(--text-muted);
  font-size: 13px;
}}
.agent-main {{ flex: 1; display: flex; flex-direction: column; min-width: 0; }}

/* ============================================================
   Lightbox
   ============================================================ */
.lightbox {{
  display: none;
  position: fixed;
  top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(0,0,0,0.85);
  backdrop-filter: blur(8px);
  z-index: 2000;
  align-items: center;
  justify-content: center;
  cursor: zoom-out;
}}
.lightbox.show {{ display: flex; }}
.lightbox img, .lightbox video {{
  max-width: 90vw;
  max-height: 90vh;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-xl);
}}
.lightbox-close {{
  position: absolute;
  top: 20px;
  right: 20px;
  width: 40px;
  height: 40px;
  border-radius: 50%;
  border: none;
  background: rgba(255,255,255,0.15);
  color: white;
  font-size: 20px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: var(--transition);
}}
.lightbox-close:hover {{ background: rgba(255,255,255,0.3); }}
.lightbox-download {{
  position: absolute;
  bottom: 20px;
  right: 20px;
  padding: 8px 20px;
  border-radius: var(--radius-full);
  border: none;
  background: var(--primary);
  color: white;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: var(--transition);
}}
.lightbox-download:hover {{ background: var(--primary-dark); }}

/* ============================================================
   Skeleton Loading Screens
   ============================================================ */
@keyframes shimmer {{
  0% {{ background-position: -400px 0; }}
  100% {{ background-position: 400px 0; }}
}}
.skeleton-card {{
  background: var(--bg-white);
  border-radius: var(--radius-lg);
  overflow: hidden;
  border: 1px solid var(--border-light);
}}
.skeleton-thumb {{
  width: 100%;
  aspect-ratio: 1;
  background: linear-gradient(90deg, #f0f0f0 25%, #e0e0e0 50%, #f0f0f0 75%);
  background-size: 800px 100%;
  animation: shimmer 1.5s infinite linear;
}}
.skeleton-body {{
  padding: 12px;
}}
.skeleton-line {{
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, #f0f0f0 25%, #e0e0e0 50%, #f0f0f0 75%);
  background-size: 800px 100%;
  animation: shimmer 1.5s infinite linear;
  margin-bottom: 8px;
}}
.skeleton-line.short {{ width: 60%; }}
.skeleton-line.medium {{ width: 80%; }}
.skeleton-line.xshort {{ width: 40%; }}

/* Enhanced task detail modal */
.task-detail-prompt-box {{
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 12px 16px;
  font-size: 13px;
  line-height: 1.8;
  color: var(--text);
  margin: 12px 0;
  max-height: 200px;
  overflow-y: auto;
  position: relative;
  word-break: break-all;
}}
.task-detail-prompt-box .copy-btn {{
  position: absolute;
  top: 8px;
  right: 8px;
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 4px 10px;
  font-size: 11px;
  cursor: pointer;
  color: var(--text-secondary);
  transition: var(--transition);
}}
.task-detail-prompt-box .copy-btn:hover {{ background: var(--primary-light); color: var(--primary); }}
.task-detail-info {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  font-size: 13px;
  margin-bottom: 12px;
}}
.task-detail-actions {{
  display: flex;
  gap: 8px;
  margin-top: 16px;
  flex-wrap: wrap;
}}
.task-detail-actions .btn-action {{
  padding: 8px 16px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-white);
  font-size: 13px;
  cursor: pointer;
  transition: var(--transition);
  color: var(--text);
  display: flex;
  align-items: center;
  gap: 4px;
}}
.task-detail-actions .btn-action:hover {{ border-color: var(--primary); color: var(--primary); }}
.task-detail-actions .btn-action.primary {{ background: var(--primary); color: white; border-color: var(--primary); }}
.task-detail-actions .btn-action.primary:hover {{ background: var(--primary-dark); }}

/* ============================================================
   Toast
   ============================================================ */
.toast-container {{
  position: fixed;
  top: 20px;
  right: 20px;
  z-index: 9999;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.toast {{
  padding: 12px 20px;
  border-radius: var(--radius-md);
  background: var(--bg-white);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-lg);
  font-size: 13px;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 8px;
  animation: slideIn 0.3s ease;
  max-width: 360px;
}}
.toast.toast-success {{ border-color: var(--success); }}
.toast.toast-success .toast-icon {{ color: var(--success); }}
.toast.toast-error {{ border-color: var(--error); }}
.toast.toast-error .toast-icon {{ color: var(--error); }}
.toast.toast-info {{ border-color: var(--primary); }}
.toast.toast-info .toast-icon {{ color: var(--primary); }}
@keyframes slideIn {{
  from {{ transform: translateX(100%); opacity: 0; }}
  to {{ transform: translateX(0); opacity: 1; }}
}}

/* ============================================================
   Loading / Spinner
   ============================================================ */
.spinner {{
  width: 20px;
  height: 20px;
  border: 2.5px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.7s linear infinite;
}}
@keyframes spin {{ to {{ transform: rotate(360deg); }} }}
.spinner-sm {{ width: 14px; height: 14px; border-width: 2px; }}

.empty-state {{
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 60px 20px;
  color: var(--text-muted);
  gap: 12px;
}}
.empty-state .empty-icon {{ font-size: 48px; opacity: 0.5; }}
.empty-state .empty-text {{ font-size: 14px; }}

/* Upload hidden input */
.hidden {{ display: none !important; }}

/* ============================================================
   Inspiration Page
   ============================================================ */
.inspire-page {{
  padding: 24px;
  overflow-y: auto;
}}
.inspire-header {{
  margin-bottom: 24px;
}}
.inspire-header h2 {{
  font-size: 22px;
  font-weight: 700;
  color: var(--text);
}}
.inspire-header p {{
  font-size: 13px;
  color: var(--text-muted);
  margin-top: 4px;
}}
.inspire-search {{
  width: 100%;
  max-width: 480px;
  padding: 10px 16px;
  border: 1.5px solid var(--border);
  border-radius: var(--radius-full);
  font-size: 14px;
  font-family: var(--font);
  outline: none;
  transition: var(--transition);
  margin-bottom: 24px;
  background: var(--bg-white);
  color: var(--text);
}}
.inspire-search:focus {{
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(0,200,255,0.1);
}}
.inspire-search::placeholder {{ color: var(--text-muted); }}
.inspire-category {{
  margin-bottom: 28px;
}}
.inspire-category-title {{
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
}}
.inspire-grid {{
  columns: 5;
  column-gap: 10px;
  padding: 0 4px;
}}
.inspire-card {{
  break-inside: avoid;
  margin-bottom: 10px;
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  overflow: visible;
  cursor: pointer;
  transition: var(--transition);
  display: inline-block;
  width: 100%;
}}
.inspire-card:hover {{
  border-color: var(--primary);
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}}
.inspire-card-img {{
  width: 100%;
  display: block;
  object-fit: cover;
  max-height: 280px;
  min-height: 80px;
  background: var(--bg);
  border-radius: var(--radius-md) var(--radius-md) 0 0;
}}
.inspire-card-body {{
  padding: 10px 12px;
}}
.inspire-card-text {{
  font-size: 12px;
  color: var(--text);
  line-height: 1.6;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  word-break: break-all;
  white-space: normal;
  margin-bottom: 8px;
}}
.inspire-card-footer {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}}
.inspire-card-author {{
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}}
.inspire-card-avatar {{
  width: 20px;
  height: 20px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
  background: var(--bg);
}}
.inspire-card-name {{
  font-size: 11px;
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.inspire-card-likes {{
  display: flex;
  align-items: center;
  gap: 3px;
  font-size: 11px;
  color: var(--text-muted);
  flex-shrink: 0;
}}
.inspire-card-likes .like-icon {{
  color: #ff4757;
  font-size: 12px;
}}

/* Inspiration Detail Modal */
.inspire-detail-overlay {{
  display: none;
  position: fixed;
  top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(0,0,0,0.85);
  z-index: 1000;
  justify-content: center;
  align-items: center;
  padding: 20px;
}}
.inspire-detail-overlay.show {{
  display: flex;
}}
.inspire-detail-card {{
  background: var(--bg-white);
  border-radius: 16px;
  max-width: 800px;
  width: 100%;
  max-height: 90vh;
  overflow-y: auto;
  position: relative;
  box-shadow: 0 20px 60px rgba(0,0,0,0.5);
}}
.inspire-detail-close {{
  position: absolute;
  top: 12px; right: 12px;
  width: 36px; height: 36px;
  border-radius: 50%;
  background: rgba(0,0,0,0.5);
  color: #fff;
  border: none;
  font-size: 20px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 10;
  transition: background 0.2s;
}}
.inspire-detail-close:hover {{ background: rgba(0,0,0,0.7); }}
.inspire-detail-img {{
  width: 100%;
  display: block;
  border-radius: 16px 16px 0 0;
  object-fit: contain;
  max-height: 60vh;
  background: #111;
}}
.inspire-detail-body {{
  padding: 20px;
}}
.inspire-detail-prompt {{
  font-size: 15px;
  line-height: 1.7;
  color: var(--text);
  margin-bottom: 16px;
  white-space: pre-wrap;
  word-break: break-word;
}}
.inspire-detail-meta {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 0;
  border-top: 1px solid var(--border);
}}
.inspire-detail-author {{
  display: flex;
  align-items: center;
  gap: 10px;
}}
.inspire-detail-author img {{
  width: 32px; height: 32px;
  border-radius: 50%;
}}
.inspire-detail-author span {{
  font-size: 14px;
  font-weight: 500;
}}
.inspire-detail-likes {{
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--text-muted);
  font-size: 14px;
}}
.inspire-detail-likes .like-icon {{ color: #ff4757; }}
.inspire-detail-actions {{
  display: flex;
  gap: 10px;
  margin-top: 16px;
}}
.inspire-detail-actions .btn {{
  flex: 1;
  padding: 12px 20px;
  font-size: 15px;
  border-radius: 10px;
  cursor: pointer;
}}
@media (max-width: 640px) {{
  .inspire-detail-overlay {{ padding: 10px; }}
  .inspire-detail-card {{ border-radius: 12px; max-height: 95vh; }}
  .inspire-detail-img {{ max-height: 50vh; border-radius: 12px 12px 0 0; }}
  .inspire-detail-body {{ padding: 16px; }}
  .inspire-detail-prompt {{ font-size: 14px; }}
  .inspire-detail-actions .btn {{ padding: 10px 16px; font-size: 14px; }}
}}

/* Audio player in task cards */
.task-audio-player {{
  margin-top: 8px;
  width: 100%;
  max-width: 300px;
}}
.task-audio-player audio {{
  width: 100%;
  height: 36px;
}}

/* ============================================================
   Mobile: Bottom Tab Navigation
   ============================================================ */
.mobile-nav {{
  display: none;
  position: fixed;
  bottom: 0;
  left: 0;
  right: 0;
  height: 60px;
  background: var(--bg-white);
  border-top: 1px solid var(--border);
  z-index: 200;
  padding-bottom: env(safe-area-inset-bottom, 0);
}}
.mobile-nav-inner {{
  display: flex;
  align-items: center;
  justify-content: space-around;
  height: 100%;
  max-width: 500px;
  margin: 0 auto;
}}
.mobile-nav-item {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 6px 12px;
  cursor: pointer;
  color: var(--text-muted);
  transition: var(--transition);
  position: relative;
  -webkit-tap-highlight-color: transparent;
}}
.mobile-nav-item:active {{ transform: scale(0.92); }}
.mobile-nav-item.active {{ color: var(--primary); }}
.mobile-nav-item .mn-icon {{ font-size: 22px; line-height: 1; }}
.mobile-nav-item .mn-label {{ font-size: 10px; font-weight: 500; }}
.mobile-nav-badge {{
  position: absolute;
  top: 2px;
  right: 4px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  background: var(--error);
  color: white;
  border-radius: 8px;
  font-size: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
}}

/* ============================================================
   Responsive — Tablet (768px)
   ============================================================ */
@media (max-width: 768px) {{
  .sidebar {{ width: 56px; min-width: 56px; }}
  .nav-label {{ font-size: 10px; }}
  .header-bar {{ padding: 0 12px; }}
  .gen-center {{ padding: 20px 16px; }}
  .prompt-container {{ max-width: 100%; }}
  .gen-brand h1 {{ font-size: 22px; }}
  .model-card {{ min-width: 120px; }}
  .assets-grid {{ grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); }}
  .task-card {{ flex-direction: column; align-items: flex-start; }}
  .inspire-grid {{ columns: 3; column-gap: 8px; }}
}}

/* ============================================================
   Responsive — Mobile (≤640px) — Bottom Tab Nav
   ============================================================ */
@media (max-width: 640px) {{
  /* Hide sidebar, show bottom nav */
  .sidebar {{ display: none !important; }}
  .mobile-nav {{ display: block; }}

  /* Main fills entire screen, padded for bottom nav */
  .main {{ width: 100%; }}
  .content {{ padding-bottom: 70px; }}

  /* Header: compact */
  .header-bar {{
    height: 48px;
    min-height: 48px;
    padding: 0 12px;
    gap: 8px;
  }}
  .header-title {{ font-size: 14px; }}
  .header-subtitle {{ display: none; }}
  .header-credit {{
    padding: 4px 10px;
    font-size: 11px;
  }}
  .header-queue {{
    padding: 4px 10px;
    font-size: 11px;
  }}

  /* Generate page */
  .gen-center {{
    padding: 16px 12px;
    gap: 16px;
  }}
  .gen-brand {{ margin-bottom: 4px; }}
  .gen-brand h1 {{ font-size: 20px; }}
  .gen-brand p {{ font-size: 12px; }}

  /* Type tabs: horizontal scroll */
  .gen-type-tabs {{
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    gap: 6px;
    padding: 0 4px;
    touch-action: manipulation;
  }}
  .gen-type-tabs::-webkit-scrollbar {{ display: none; }}
  .gen-type-tab {{
    padding: 6px 12px;
    font-size: 12px;
    white-space: nowrap;
    flex-shrink: 0;
    touch-action: manipulation;
    -webkit-tap-highlight-color: transparent;
  }}

  /* Prompt box */
  .prompt-container {{ max-width: 100%; }}
  .prompt-box textarea {{
    font-size: 15px;
    min-height: 80px;
  }}

  /* Options */
  .gen-options {{ gap: 12px; }}
  .option-row {{ flex-wrap: wrap; gap: 8px; }}
  .option-label {{
    width: 48px;
    font-size: 12px;
  }}

  /* Model cards: smaller */
  .model-card {{
    min-width: 100px;
    padding: 8px 10px;
  }}
  .model-card .mc-name {{ font-size: 12px; }}
  .model-card .mc-tag {{ font-size: 10px; }}
  .model-card .mc-quality {{ font-size: 8px; padding: 1px 4px; }}

  /* Ratio pills */
  .ratio-pill {{
    padding: 5px 10px;
    font-size: 11px;
    gap: 4px;
  }}

  /* Preset chips */
  .preset-chip {{
    padding: 4px 10px;
    font-size: 11px;
  }}

  /* Generate button */
  .prompt-submit {{
    width: 36px;
    height: 36px;
  }}

  /* Tasks page */
  .tasks-page {{ padding: 16px 12px; }}
  .tasks-header {{ margin-bottom: 16px; }}
  .tasks-header h2 {{ font-size: 16px; }}
  .task-card {{
    padding: 12px;
    gap: 12px;
  }}
  .task-thumb {{ width: 44px; height: 44px; font-size: 18px; }}
  .task-prompt {{ font-size: 12px; }}
  .task-meta {{ font-size: 11px; }}
  .task-type-badge {{ font-size: 10px; padding: 2px 6px; }}
  .task-status-badge {{ font-size: 10px; padding: 2px 6px; }}
  .task-actions {{ gap: 6px; }}
  .task-action-btn {{ padding: 4px 10px; font-size: 11px; }}

  /* Assets page */
  .assets-page {{ padding: 16px 12px; }}
  .assets-header {{ margin-bottom: 16px; }}
  .assets-header h2 {{ font-size: 16px; }}
  .filter-bar {{ gap: 6px; margin-bottom: 16px; }}
  .filter-pill {{ padding: 5px 12px; font-size: 11px; }}
  .assets-grid {{
    grid-template-columns: repeat(2, 1fr);
    gap: 10px;
  }}
  .asset-card {{ border-radius: var(--radius-md); }}
  .asset-overlay {{ font-size: 12px; }}

  /* Inspire page */
  .inspire-page {{ padding: 16px 12px; }}
  .inspire-header {{ margin-bottom: 16px; }}
  .inspire-header h2 {{ font-size: 18px; }}
  .inspire-search {{
    padding: 8px 14px;
    font-size: 13px;
    margin-bottom: 16px;
  }}
  .inspire-category {{ margin-bottom: 20px; }}
  .inspire-category-title {{ font-size: 14px; margin-bottom: 10px; }}
  .inspire-grid {{ columns: 2; column-gap: 8px; }}
  .inspire-card-text {{ font-size: 11px; -webkit-line-clamp: 2; }}
  .inspire-card-body {{ padding: 8px; }}

  /* Lightbox / modal */
  .lightbox-content {{
    max-width: 95vw;
    max-height: 85vh;
  }}

  /* Toast */
  .toast-container {{
    top: auto;
    bottom: 76px;
    left: 12px;
    right: 12px;
    transform: none;
  }}
  .toast {{
    font-size: 13px;
    padding: 10px 14px;
  }}

  /* Image preview strip */
  .image-preview-strip {{
    gap: 6px;
  }}
  .image-preview-item {{
    width: 48px;
    height: 48px;
  }}

  /* Voice select */
  .voice-select {{
    font-size: 13px;
    padding: 6px 10px;
  }}
}}

/* ============================================================
   Responsive — Small phones (≤380px)
   ============================================================ */
@media (max-width: 380px) {{
  .gen-brand h1 {{ font-size: 18px; }}
  .prompt-box textarea {{ font-size: 14px; min-height: 70px; }}
  .model-card {{ min-width: 88px; padding: 6px 8px; }}
  .model-card .mc-name {{ font-size: 11px; }}
  .assets-grid {{ grid-template-columns: repeat(2, 1fr); gap: 8px; }}
  .gen-type-tab {{ padding: 5px 10px; font-size: 11px; }}
}}

/* Agent mobile responsive */
@media (max-width: 640px) {{
  .agent-sidebar {{
    position: fixed;
    top: 0;
    left: 0;
    width: 280px;
    height: 100%;
    z-index: 1000;
    transform: translateX(-100%);
    transition: transform 0.3s ease;
    display: flex !important;
    box-shadow: 2px 0 12px rgba(0,0,0,0.15);
  }}
  .agent-sidebar.mobile-open {{
    transform: translateX(0);
  }}
  .agent-sidebar-overlay {{
    display: none;
    position: fixed;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    background: rgba(0,0,0,0.4);
    z-index: 999;
  }}
  .agent-sidebar-overlay.show {{
    display: block;
  }}
  .agent-history-btn {{
    display: flex !important;
  }}
  .agent-wrap {{ padding: 0 12px; }}
  .agent-messages {{ padding: 16px 0; gap: 14px; }}
  .agent-welcome {{ padding: 40px 0 24px; }}
  .agent-welcome-title {{ font-size: 18px; }}
  .agent-welcome-desc {{ font-size: 13px; }}
  .agent-suggestions {{ grid-template-columns: 1fr 1fr; gap: 8px; }}
  .agent-suggest-btn {{ padding: 10px 8px; }}
  .agent-suggest-btn .suggest-icon {{ font-size: 16px; }}
  .agent-suggest-btn .suggest-text {{ font-size: 11px; }}
  .agent-msg {{ gap: 8px; }}
  .agent-avatar {{ width: 28px; height: 28px; font-size: 14px; }}
  .agent-bubble {{ padding: 10px 14px; font-size: 13px; }}
  .agent-reasoning {{ padding: 10px 12px; font-size: 12px; max-height: 150px; }}
  .agent-input-area {{ padding: 10px 0; gap: 8px; }}
  .agent-input-area textarea {{ font-size: 14px; min-height: 40px; padding: 10px 12px; }}
  .agent-send-btn {{ width: 36px; height: 36px; font-size: 16px; }}
}}

/* User menu */
.header-user {{ position: relative; }}
.user-btn {{
  display: flex; align-items: center; gap: 6px;
  padding: 6px 12px; border-radius: 20px;
  background: var(--bg); border: 1px solid var(--border);
  cursor: pointer; font-size: 13px; color: var(--text);
  transition: all .2s;
}}
.user-btn:hover {{ border-color: var(--primary); }}
.user-icon {{ font-size: 16px; }}
.user-menu {{
  position: absolute; top: 100%; right: 0; margin-top: 8px;
  background: var(--bg-white); border: 1px solid var(--border);
  border-radius: var(--radius-md); box-shadow: var(--shadow-lg);
  min-width: 140px; z-index: 100; overflow: hidden;
}}
.user-menu-item {{
  padding: 10px 16px; font-size: 13px; cursor: pointer;
  transition: background .15s; color: var(--text);
}}
.user-menu-item:hover {{ background: var(--bg); }}
/* Credit history */
.credit-history {{ padding: 16px; }}
.credit-filters {{ display: flex; gap: 8px; margin-bottom: 16px; }}
.credit-filter {{
  padding: 6px 16px; border-radius: 16px; border: 1px solid var(--border);
  background: var(--bg); color: var(--text-muted); font-size: 13px; cursor: pointer;
  transition: all 0.2s;
}}
.credit-filter.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
.credit-filter:hover:not(.active) {{ border-color: var(--primary); color: var(--primary); }}
.credit-records {{ display: flex; flex-direction: column; gap: 8px; max-height: 60vh; overflow-y: auto; }}
.credit-record {{ display: flex; align-items: center; gap: 12px; padding: 12px; background: var(--card); border-radius: 10px; }}
.credit-record-icon {{ font-size: 20px; }}
.credit-record-info {{ flex: 1; min-width: 0; }}
.credit-record-prompt {{ font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.credit-record-meta {{ font-size: 11px; color: var(--text-muted); }}
.credit-record-right {{ text-align: right; }}
.credit-record-cost {{ font-size: 16px; font-weight: 700; }}
.credit-record-cost.expense {{ color: #ef4444; }}
.credit-record-cost.income {{ color: #22c55e; }}
.credit-load-more {{ text-align: center; padding: 16px; }}
.credit-load-more button {{
  padding: 8px 24px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--bg); color: var(--text); cursor: pointer; font-size: 13px;
}}
.credit-load-more button:hover {{ border-color: var(--primary); color: var(--primary); }}
/* Login dialog */
.login-overlay {{
  display: none; position: fixed; inset: 0;
  background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);
  z-index: 2000; align-items: center; justify-content: center;
}}
.login-overlay.show {{ display: flex; }}
.login-modal {{
  background: var(--bg-white); border-radius: var(--radius-xl);
  width: 90%; max-width: 440px; overflow: hidden;
  box-shadow: var(--shadow-xl);
}}
.login-header {{
  display: flex; align-items: center; justify-content: space-between;
  padding: 20px 24px; border-bottom: 1px solid var(--border);
}}
.login-header h3 {{ margin: 0; font-size: 18px; }}
.login-close {{
  width: 32px; height: 32px; border-radius: 50%;
  border: none; background: var(--bg); font-size: 18px;
  cursor: pointer; color: var(--text-muted);
}}
.login-close:hover {{ background: var(--border); }}
.login-body {{ padding: 24px; }}
.login-hint {{ font-size: 13px; color: var(--text-muted); margin: 0 0 12px; }}
.login-steps {{
  font-size: 13px; color: var(--text-secondary); margin: 0 0 20px;
  padding-left: 20px; line-height: 1.8;
}}
.login-steps a {{ color: var(--primary); text-decoration: none; }}
.login-steps code {{
  background: var(--bg); padding: 2px 6px; border-radius: 4px;
  font-size: 12px;
}}
.login-field {{ margin-bottom: 16px; }}
.login-field label {{
  display: block; font-size: 13px; font-weight: 500;
  margin-bottom: 6px; color: var(--text);
}}
.login-field input {{
  width: 100%; padding: 10px 14px; border-radius: var(--radius-md);
  border: 1px solid var(--border); background: var(--bg);
  color: var(--text); font-size: 14px; outline: none;
  transition: border-color .2s; box-sizing: border-box;
}}
.login-field input:focus {{ border-color: var(--primary); }}
.login-error {{
  color: var(--error); font-size: 13px; margin-bottom: 12px;
  min-height: 20px;
}}
.login-submit {{
  width: 100%; padding: 12px; border-radius: var(--radius-md);
  border: none; background: linear-gradient(135deg, var(--primary), var(--primary-dark));
  color: #fff; font-size: 14px; font-weight: 600;
  cursor: pointer; transition: opacity .2s;
}}
.login-submit:hover {{ opacity: 0.9; }}

/* ============================================================
   Search Bar (Tasks & Assets)
   ============================================================ */
.search-bar {{
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 20px;
}}
.search-input-wrap {{
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--bg-white);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0 14px;
  transition: var(--transition);
}}
.search-input-wrap:focus-within {{
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(0,200,255,0.1);
}}
.search-input-wrap .search-icon {{
  font-size: 16px;
  color: var(--text-muted);
  flex-shrink: 0;
}}
.search-input-wrap input {{
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  font-size: 14px;
  font-family: var(--font);
  color: var(--text);
  padding: 10px 0;
}}
.search-input-wrap input::placeholder {{
  color: var(--text-muted);
}}
.filter-pills {{
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}}

/* ============================================================
   Stats Modal
   ============================================================ */
.stats-overlay {{
  display: none;
  position: fixed;
  top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(0,0,0,0.5);
  backdrop-filter: blur(4px);
  z-index: 1000;
  align-items: center;
  justify-content: center;
}}
.stats-overlay.show {{ display: flex; }}
.stats-modal {{
  background: var(--bg-white);
  border-radius: var(--radius-xl);
  padding: 28px;
  max-width: 560px;
  width: 90%;
  max-height: 80vh;
  overflow-y: auto;
  box-shadow: var(--shadow-xl);
}}
.stats-header {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}}
.stats-header h3 {{ font-size: 18px; font-weight: 600; }}
.stats-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 12px;
  margin-bottom: 24px;
}}
.stats-card {{
  background: var(--bg);
  border-radius: var(--radius-md);
  padding: 14px;
  text-align: center;
}}
.stats-card .sc-value {{
  font-size: 24px;
  font-weight: 700;
  color: var(--primary);
}}
.stats-card .sc-label {{
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
}}
.stats-section-title {{
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
  margin-bottom: 12px;
}}
.stats-section {{
  margin-bottom: 24px;
}}
.stats-section:last-child {{
  margin-bottom: 0;
}}
.stats-bar-chart {{
  display: flex;
  align-items: flex-end;
  gap: 8px;
  height: 140px;
  padding: 0 4px;
  margin-bottom: 8px;
}}
.stats-bar {{
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  height: 100%;
  justify-content: flex-end;
}}
.stats-bar-fill {{
  width: 100%;
  max-width: 40px;
  background: var(--primary-gradient);
  border-radius: 4px 4px 0 0;
  min-height: 2px;
  transition: height 0.3s ease;
}}
.stats-bar-label {{
  font-size: 10px;
  color: var(--text-muted);
  white-space: nowrap;
}}
.stats-bar-value {{
  font-size: 11px;
  font-weight: 600;
  color: var(--text);
}}
.header-stats-btn {{
  width: 32px;
  height: 32px;
  border-radius: 50%;
  border: 1px solid var(--border);
  background: var(--bg-white);
  color: var(--text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  transition: var(--transition);
}}
.header-stats-btn:hover {{
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-light);
}}

/* ============================================================
   Keyboard Shortcut Help
   ============================================================ */
.shortcut-help {{
  position: fixed;
  bottom: 16px;
  right: 16px;
  z-index: 50;
}}
.shortcut-help-btn {{
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid var(--border);
  background: var(--bg-white);
  color: var(--text-muted);
  cursor: pointer;
  font-size: 14px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: var(--transition);
}}
.shortcut-help-btn:hover {{
  border-color: var(--primary);
  color: var(--primary);
}}
.shortcut-tooltip {{
  display: none;
  position: absolute;
  bottom: 36px;
  right: 0;
  background: var(--bg-white);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px 18px;
  box-shadow: var(--shadow-lg);
  min-width: 200px;
  font-size: 12px;
  white-space: nowrap;
}}
.shortcut-help:hover .shortcut-tooltip {{
  display: block;
}}
.shortcut-tooltip h4 {{
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
  color: var(--text);
}}
.shortcut-row {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 3px 0;
  gap: 16px;
}}
.shortcut-key {{
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 1px 6px;
  font-family: monospace;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-secondary);
}}
.shortcut-desc {{
  color: var(--text-muted);
}}
/* === New Feature Styles === */
.adv-opt-section {{
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px 0;
}}
.adv-opt-section label {{
  font-size: 12px;
  color: var(--text-muted);
  font-weight: 500;
}}
.adv-opt-section textarea {{
  width: 100%;
  min-height: 50px;
  padding: 8px 10px;
  border: 1.5px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
  color: var(--text);
  font-size: 13px;
  resize: vertical;
  outline: none;
  font-family: inherit;
  transition: border-color .2s;
}}
.adv-opt-section textarea:focus {{
  border-color: var(--primary);
}}
.adv-opt-section input[type="number"] {{
  width: 120px;
  padding: 6px 10px;
  border: 1.5px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
  color: var(--text);
  font-size: 13px;
  outline: none;
}}
.strength-row {{
  display: flex;
  align-items: center;
  gap: 10px;
}}
.strength-row input[type="range"] {{
  flex: 1;
  max-width: 180px;
  accent-color: var(--primary);
}}
.strength-val {{
  font-size: 12px;
  color: var(--text-muted);
  min-width: 32px;
  text-align: center;
}}
/* Last frame upload */
.last-frame-area {{
  display: flex;
  gap: 12px;
  align-items: flex-start;
}}
.frame-upload-box {{
  flex: 1;
  border: 2px dashed var(--border);
  border-radius: var(--radius-lg);
  padding: 16px;
  text-align: center;
  cursor: pointer;
  transition: var(--transition);
  position: relative;
  min-height: 80px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
}}
.frame-upload-box:hover {{
  border-color: var(--primary);
  background: rgba(0,200,255,0.03);
}}
.frame-upload-box .frame-label {{
  font-size: 12px;
  color: var(--text-muted);
  font-weight: 500;
}}
.frame-upload-box .frame-icon {{
  font-size: 20px;
}}
.frame-upload-box img {{
  max-width: 100%;
  max-height: 80px;
  border-radius: var(--radius-sm);
  object-fit: cover;
}}
/* HD button */
.hd-btn {{
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 14px;
  border-radius: var(--radius-md);
  border: 1.5px solid var(--primary);
  background: transparent;
  color: var(--primary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: var(--transition);
  margin-top: 8px;
}}
.hd-btn:hover {{
  background: var(--primary);
  color: white;
}}
.hd-btn:disabled {{
  opacity: 0.5;
  cursor: not-allowed;
}}

.multi-ref-grid {{
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 8px;
}}
.multi-ref-thumb {{
  width: 60px;
  height: 60px;
  border-radius: var(--radius-md);
  object-fit: cover;
  border: 2px solid var(--border);
}}
.multi-ref-add {{
  width: 60px;
  height: 60px;
  border-radius: var(--radius-md);
  border: 2px dashed var(--border);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  color: var(--text-muted);
  cursor: pointer;
  transition: var(--transition);
}}
.multi-ref-add:hover {{
  border-color: var(--primary);
  color: var(--primary);
}}
</style>
</head>
<body>
<div class="app">

  <!-- Sidebar -->
  <aside class="sidebar">
    <div class="sidebar-logo" title="即梦控制台">J</div>
    <nav class="sidebar-nav">
      <div class="nav-item" data-page="inspire" title="灵感">
        <span class="nav-icon">💡</span>
        <span class="nav-label">灵感</span>
      </div>
      <div class="nav-item" data-page="agent" title="Agent">
        <span class="nav-icon">🤖</span>
        <span class="nav-label">Agent</span>
      </div>
      <div class="nav-item active" data-page="generate" title="生成">
        <span class="nav-icon">✨</span>
        <span class="nav-label">生成</span>
      </div>
      <div class="nav-item" data-page="tasks" title="任务">
        <span class="nav-icon">📋</span>
        <span class="nav-label">任务</span>
        <span class="nav-badge" id="task-badge" style="display:none">0</span>
      </div>
      <div class="nav-item" data-page="assets" title="资产">
        <span class="nav-icon">🖼️</span>
        <span class="nav-label">资产</span>
      </div>
    </nav>
  </aside>

  <!-- Main -->
  <div class="main">
    <div class="header-bar">
      <span class="header-title" id="header-title">AI 创作</span>
      <span class="header-subtitle" id="header-subtitle">描述你的想象，即刻呈现</span>
      <div class="header-spacer"></div>
      <div class="header-credit" id="header-credit" style="display:none">
        <span class="credit-icon">✨</span>
        <span id="credit-text">积分: --</span>
      </div>
      <div class="header-user" id="header-user">
        <button class="user-btn" id="user-btn" onclick="toggleUserMenu()">
          <span class="user-icon">👤</span>
          <span id="user-name">未登录</span>
        </button>
        <div class="user-menu" id="user-menu" style="display:none">
          <div class="user-menu-item" onclick="showLoginDialog()">🔑 登录</div>
          <div class="user-menu-item" onclick="doLogout()">🚪 登出</div>
          <div class="user-menu-item" onclick="refreshCredit()">💰 刷新积分</div>
          <div class="user-menu-item" onclick="showCreditHistory()">📊 积分明细</div>
        </div>
      </div>
      <div class="header-queue" id="header-queue" style="display:none">
        <span class="dot"></span>
        <span id="queue-text">队列中...</span>
      </div>
      <button class="header-stats-btn" onclick="openStats()" title="生成统计">📊</button>
    </div>

    <div class="content">

      <!-- ====== Inspiration Page ====== -->
      <div class="inspire-page" id="page-inspire" style="display:none">
        <div class="inspire-header">
          <h2>💡 灵感广场</h2>
          <p>点击任意示例，即可填入提示词开始创作</p>
        </div>
        <input type="text" class="inspire-search" id="inspire-search" placeholder="搜索灵感关键词...">
        <div id="inspire-content"></div>
      </div>

      <!-- ====== Generate Page ====== -->
      <div class="gen-page active" id="page-generate">
        <div class="gen-center">
          <div class="gen-brand">
            <h1>即梦 AI 创作</h1>
            <p>输入描述，让 AI 为你创作</p>
          </div>

          <!-- Type tabs -->
          <div class="gen-type-tabs" id="gen-type-tabs">
            <div class="gen-type-tab active" data-type="image">🎨 图片</div>
            <div class="gen-type-tab" data-type="video">🎬 视频</div>
            <div class="gen-type-tab" data-type="speech">🔊 语音</div>
            <div class="gen-type-tab" data-type="mimic">🕺 动作模仿</div>
            <div class="gen-type-tab" data-type="lipsync">🗣️ 数字人</div>
            <div class="gen-type-tab" data-type="videoparse">🔗 去水印</div>

          </div>
          <div class="gen-type-desc" id="gen-type-desc"></div>

          <!-- Prompt -->
          <div class="prompt-container">
            <!-- Image previews -->
            <div class="image-preview-strip" id="image-previews"></div>

            <div class="prompt-box">
              <textarea id="prompt-input" placeholder="描述你想要的画面，越详细效果越好..." rows="3"></textarea>

              <!-- Options toggle bar -->
              <div class="opt-toggle" id="opt-toggle" onclick="toggleOptions()">
                <span class="opt-summary" id="opt-summary">图片 · 通用 v3.0 · 1:1 · 4张</span>
                <span class="opt-toggle-icon" id="opt-toggle-icon">▼</span>
              </div>

              <!-- Collapsible options -->
              <div class="opt-drawer" id="opt-drawer">
                <!-- Model selector -->
                <div class="opt-section">
                  <span class="opt-section-label">模型</span>
                  <div class="model-scroll-wrap">
                    <div class="model-scroll" id="model-scroll"></div>
                  </div>
                </div>

                <!-- Ratio -->
                <div class="opt-section" id="ratio-row">
                  <span class="opt-section-label">比例</span>
                  <div class="ratio-pills" id="ratio-pills"></div>
                </div>

                <!-- Duration (video only) -->
                <div class="opt-section" id="duration-row" style="display:none">
                  <span class="opt-section-label">时长</span>
                  <div class="preset-chips" id="duration-chips"></div>
                </div>

                <!-- Num images (image only) -->
                <div class="opt-section" id="num-images-row">
                  <span class="opt-section-label">数量</span>
                  <div class="preset-chips" id="num-images-chips"></div>
                </div>

                <!-- Voice selector (speech only) -->
                <div class="opt-section" id="voice-row" style="display:none">
                  <span class="opt-section-label">音色</span>
                  <div class="voice-pills" id="voice-pills"></div>
                </div>

                <!-- Speed (speech only) -->
                <div class="opt-section" id="speed-row" style="display:none">
                  <span class="opt-section-label">语速</span>
                  <input type="range" id="speed-input" min="0.5" max="2.0" step="0.1" value="1.0" style="width:120px">
                  <span id="speed-label" style="font-size:11px;color:var(--text-muted);width:28px;text-align:center">1.0x</span>
                </div>

                <!-- Advanced Options -->
                <div class="adv-opt-section" id="adv-negative-row">
                  <label>反向提示词</label>
                  <textarea id="negative-prompt-input" placeholder="不想出现的内容（可选）" rows="2"></textarea>
                </div>
                <div class="opt-section" id="adv-seed-row">
                  <span class="opt-section-label">Seed</span>
                  <input type="number" id="seed-input" placeholder="留空随机" min="0" style="width:120px">
                </div>
                <div class="opt-section" id="adv-strength-row" style="display:none">
                  <span class="opt-section-label">强度</span>
                  <div class="strength-row">
                    <input type="range" id="strength-input" min="0" max="100" value="50" step="1">
                    <span class="strength-val" id="strength-label">50%</span>
                  </div>
                </div>
                <div class="adv-opt-section" id="adv-multi-ref-row" style="display:none">
                  <label>多图参考</label>
                  <div class="multi-ref-grid" id="multi-ref-grid">
                    <div class="multi-ref-add" id="multi-ref-add" title="添加参考图">+</div>
                  </div>
                  <input type="file" id="multi-ref-input" class="hidden" accept="image/*" multiple>
                </div>
                <div class="adv-opt-section" id="adv-lastframe-row" style="display:none">
                  <label>首帧/尾帧上传</label>
                  <div class="last-frame-area">
                    <div class="frame-upload-box" id="first-frame-box">
                      <span class="frame-icon">🖼️</span>
                      <span class="frame-label">首帧</span>
                    </div>
                    <div class="frame-upload-box" id="last-frame-box">
                      <span class="frame-icon">🎬</span>
                      <span class="frame-label">尾帧（可选）</span>
                    </div>
                  </div>
                  <input type="file" id="last-frame-input" class="hidden" accept="image/*">
                </div>
              </div>

              <div class="prompt-actions">
                <button class="prompt-upload-btn" id="upload-btn" title="上传参考图片">+</button>
                <input type="file" id="file-input" class="hidden" accept="image/*,video/*">
                <span class="prompt-spacer"></span>
                <span class="prompt-char-count" id="char-count">0</span>
                <button class="prompt-submit" id="submit-btn" title="开始生成">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- ====== Video Parse Section (inside gen-page) ====== -->
      <div id="videoparse-section" style="display:none; padding: 0 24px 24px;">
        <div style="max-width:720px; margin:0 auto;">
          <div style="background:var(--card-bg); border:1px solid var(--border); border-radius:16px; padding:32px; margin-top:16px;">
            <h3 style="margin:0 0 8px; font-size:18px; font-weight:600;">🔗 短视频去水印解析</h3>
            <p style="margin:0 0 24px; color:var(--text-muted); font-size:14px;">粘贴分享链接，一键获取无水印视频</p>

            <!-- 平台标签 -->
            <div id="vp-platforms" style="display:flex; flex-wrap:wrap; gap:8px; margin-bottom:20px;">
              <span class="vp-platform-pill active" data-platform="">🔍 自动识别</span>
              <span class="vp-platform-pill" data-platform="douyin">🎵 抖音</span>
              <span class="vp-platform-pill" data-platform="bilibili">📺 B站</span>
              <span class="vp-platform-pill" data-platform="xiaohongshu">📕 小红书</span>
              <span class="vp-platform-pill" data-platform="kuaishou">⚡ 快手</span>
              <span class="vp-platform-pill" data-platform="weibo">🌐 微博</span>
              <span class="vp-platform-pill" data-platform="jimeng">🎨 即梦</span>
            </div>

            <!-- 输入框 -->
            <div style="display:flex; gap:12px; margin-bottom:16px;">
              <input type="text" id="vp-url-input" placeholder="粘贴视频分享链接..." style="flex:1; padding:12px 16px; border-radius:10px; border:1px solid var(--border); background:var(--bg); color:var(--text); font-size:14px; outline:none; transition:border-color .2s;">
              <button id="vp-parse-btn" style="padding:12px 28px; border-radius:10px; border:none; background:linear-gradient(135deg,#6366f1,#8b5cf6); color:#fff; font-size:14px; font-weight:600; cursor:pointer; transition:opacity .2s; white-space:nowrap;">解析</button>
            </div>

            <!-- 结果区域 -->
            <div id="vp-result" style="display:none;">
              <div style="background:var(--bg); border-radius:12px; padding:20px; border:1px solid var(--border);">
                <div id="vp-result-content"></div>
              </div>
            </div>

            <!-- 历史记录 -->
            <div id="vp-history" style="margin-top:24px;">
              <h4 style="margin:0 0 12px; font-size:14px; color:var(--text-muted);">最近解析</h4>
              <div id="vp-history-list" style="display:flex; flex-direction:column; gap:8px;"></div>
            </div>
          </div>
        </div>
      </div>

      <!-- ====== Tasks Page ====== -->
      <div class="tasks-page" id="page-tasks" style="display:none">
        <div class="tasks-header">
          <h2>任务列表</h2>
          <button class="refresh-btn" id="refresh-tasks-btn">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>
            刷新
          </button>
        </div>
        <div class="search-bar">
          <div class="search-input-wrap">
            <span class="search-icon">🔍</span>
            <input type="text" id="task-search" placeholder="搜索任务...">
          </div>
          <div class="filter-pills" id="task-filter-pills">
            <div class="filter-pill active" data-task-filter="all">全部</div>
            <div class="filter-pill" data-task-filter="image">🎨 图片</div>
            <div class="filter-pill" data-task-filter="video">🎬 视频</div>
            <div class="filter-pill" data-task-filter="agent">🤖 Agent</div>
            <div class="filter-pill" data-task-filter="speech">🔊 语音</div>
          </div>
        </div>
        <div class="task-grid" id="task-grid">
          <div class="empty-state">
            <div class="empty-icon">📋</div>
            <div class="empty-text">暂无任务</div>
          </div>
        </div>
      </div>

      <!-- ====== Assets Page ====== -->
      <div class="assets-page" id="page-assets" style="display:none">
        <div class="assets-header">
          <h2>资产库</h2>
          <div class="assets-stats" id="assets-stats">
            <span class="stat-item">📊 总计: <b id="stat-total">0</b></span>
            <span class="stat-item">🖼️ 图片: <b id="stat-image">0</b></span>
            <span class="stat-item">🎬 视频: <b id="stat-video">0</b></span>
            <span class="stat-item">🔊 音频: <b id="stat-audio">0</b></span>
          </div>
          <div class="search-bar">
          <div class="search-input-wrap">
            <span class="search-icon">🔍</span>
            <input type="text" id="asset-search" placeholder="搜索资产...">
          </div>
        </div>
        <div class="assets-filter">
            <div class="filter-pill active" data-filter="all">全部</div>
            <div class="filter-pill" data-filter="image">图片</div>
            <div class="filter-pill" data-filter="video">视频</div>
          </div>
          <button class="refresh-btn" id="refresh-assets-btn" style="margin-left:8px">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>
            刷新
          </button>
        </div>
        <div class="assets-grid" id="assets-grid">
          <div class="empty-state" style="grid-column:1/-1">
            <div class="empty-icon">🖼️</div>
            <div class="empty-text">暂无资产</div>
          </div>
        </div>
      </div>

      <!-- ====== Agent Page ====== -->
      <div class="agent-page" id="page-agent" style="display:none">
        <div class="agent-sidebar-overlay" id="agent-sidebar-overlay" onclick="toggleAgentSidebar()"></div>
        <div class="agent-sidebar" id="agent-sidebar">
          <div class="agent-sidebar-header">
            <button class="agent-new-btn" onclick="agentNewConv()">＋ 新对话</button>
          </div>
          <div class="agent-conv-list" id="agent-conv-list">
            <div class="agent-conv-empty">暂无历史对话</div>
          </div>
        </div>
        <div class="agent-main">
          <div class="agent-wrap">
            <div class="agent-messages" id="agent-messages">
              <div class="agent-welcome" id="agent-welcome">
                <div class="agent-welcome-icon">🤖</div>
                <div class="agent-welcome-title">即梦 AI 助手</div>
                <div class="agent-welcome-desc">用自然语言描述你的创作需求，AI 自动理解并完成图片、视频等内容生成</div>
                <div class="agent-suggestions">
                  <button class="agent-suggest-btn" onclick="agentSuggest('一朵红色玫瑰花，背景虚化，高清摄影')">
                    <span class="suggest-icon">🌹</span>
                    <span class="suggest-text">生成一张玫瑰花图片</span>
                  </button>
                  <button class="agent-suggest-btn" onclick="agentSuggest('一只橘猫在阳光下的草地上打滚玩耍')">
                    <span class="suggest-icon">🐱</span>
                    <span class="suggest-text">生成猫咪视频</span>
                  </button>
                  <button class="agent-suggest-btn" onclick="agentSuggest('设计一个科技感的Logo，主题是量子计算')">
                    <span class="suggest-icon">🎨</span>
                    <span class="suggest-text">设计科技Logo</span>
                  </button>
                  <button class="agent-suggest-btn" onclick="agentSuggest('帮我做一张电商产品主图，白色无线耳机，简约风格')">
                    <span class="suggest-icon">🛍️</span>
                    <span class="suggest-text">电商产品主图</span>
                  </button>
                </div>
              </div>
            </div>
            <div class="agent-input-area">
              <button class="agent-history-btn" id="agent-history-btn" onclick="toggleAgentSidebar()" title="历史对话">📋</button>
              <textarea id="agent-input" placeholder="描述你想创作的内容..." rows="1"></textarea>
              <button class="agent-send-btn" id="agent-send-btn" onclick="agentSend()">➤</button>
            </div>
          </div>
        </div>
      </div>

    </div><!-- /content -->
  </div><!-- /main -->

  <!-- Mobile Bottom Nav -->
  <nav class="mobile-nav" id="mobile-nav">
    <div class="mobile-nav-inner">
      <div class="mobile-nav-item" data-page="inspire">
        <span class="mn-icon">💡</span>
        <span class="mn-label">灵感</span>
      </div>
      <div class="mobile-nav-item" data-page="agent">
        <span class="mn-icon">🤖</span>
        <span class="mn-label">Agent</span>
      </div>
      <div class="mobile-nav-item active" data-page="generate">
        <span class="mn-icon">✨</span>
        <span class="mn-label">生成</span>
      </div>
      <div class="mobile-nav-item" data-page="tasks">
        <span class="mn-icon">📋</span>
        <span class="mn-label">任务</span>
        <span class="mobile-nav-badge" id="mobile-task-badge" style="display:none">0</span>
      </div>
      <div class="mobile-nav-item" data-page="assets">
        <span class="mn-icon">🖼️</span>
        <span class="mn-label">资产</span>
      </div>
    </div>
  </nav>

</div><!-- /app -->

<!-- Task Detail Modal -->
<div class="task-detail-overlay" id="task-detail-overlay">
  <div class="task-detail-modal" id="task-detail-modal">
    <div class="task-detail-header">
      <h3 id="task-detail-title">任务详情</h3>
      <button class="modal-close" id="task-detail-close">✕</button>
    </div>
    <div id="task-detail-body"></div>
    <div class="task-detail-assets" id="task-detail-assets"></div>
  </div>
</div>

<!-- Inspiration Detail Modal -->
<div class="inspire-detail-overlay" id="inspire-detail-overlay" onclick="if(event.target===this)closeInspireDetail()">
  <div class="inspire-detail-card">
    <button class="inspire-detail-close" onclick="closeInspireDetail()">✕</button>
    <img id="inspire-detail-img" class="inspire-detail-img" src="" alt="">
    <div class="inspire-detail-body">
      <div id="inspire-detail-prompt" class="inspire-detail-prompt"></div>
      <div class="inspire-detail-meta">
        <div class="inspire-detail-author" id="inspire-detail-author">
          <img id="inspire-detail-avatar" src="" alt="">
          <span id="inspire-detail-name"></span>
        </div>
        <div class="inspire-detail-likes">
          <span class="like-icon">♥</span>
          <span id="inspire-detail-likes-count">0</span>
        </div>
      </div>
      <div class="inspire-detail-actions">
        <button class="btn btn-secondary" onclick="closeInspireDetail()">关闭</button>
        <button class="btn btn-primary" id="inspire-detail-use-btn" onclick="useInspireFromDetail()">✨ 使用此提示词</button>
      </div>
    </div>
  </div>
</div>

<!-- Lightbox -->
<div class="lightbox" id="lightbox">
  <button class="lightbox-close" id="lightbox-close">✕</button>
  <button class="lightbox-download" id="lightbox-download">下载</button>
</div>

<!-- Toast container -->
<div class="toast-container" id="toast-container"></div>

<script>
/* ============================================================
   Application State & Data
   ============================================================ */
const IMAGE_MODELS = {image_models_json};
const VIDEO_MODELS = {video_models_json};
const OMNI_MODELS = {omni_models_json};
const LIPSYNC_MODELS = {lipsync_models_json};
const VOICES = {voices_json};

const IMAGE_RATIOS = ['1:1', '16:9', '9:16', '3:2', '2:3', '4:3', '3:4'];
const VIDEO_RATIOS = ['16:9', '9:16', '1:1'];

const STATUS_MAP = {{
  10: {{ text: '已完成', cls: 'badge-success' }},
  20: {{ text: '排队中', cls: 'badge-warning' }},
  30: {{ text: '失败', cls: 'badge-error' }},
  42: {{ text: '后处理', cls: 'badge-info' }},
  45: {{ text: '渲染中', cls: 'badge-info' }},
  50: {{ text: '已完成', cls: 'badge-success' }},
  'completed': {{ text: '已完成', cls: 'badge-success' }},
  'processing': {{ text: '生成中', cls: 'badge-warning' }},
  'post_processing': {{ text: '后处理', cls: 'badge-info' }},
  'finalizing': {{ text: '渲染中', cls: 'badge-info' }},
  'failed': {{ text: '失败', cls: 'badge-error' }},
  'cancelled': {{ text: '已取消', cls: 'badge-error' }},
}};

const TYPE_ICONS = {{ image: '🎨', video: '🎬', speech: '🔊', omni: '🎭', mimic: '🕺', lipsync: '🗣️' }};

let state = {{
  page: 'generate',
  genType: 'image',       // image | video | speech | mimic | lipsync
  selectedModel: '',
  selectedRatio: '1:1',
  selectedVoice: VOICES.length ? VOICES[0].id : '',
  selectedDuration: 5,    // video duration in seconds
  selectedNumImages: 4,   // number of images to generate
  uploadedImages: [],      // {{ uri, preview_url, filename }}
  uploadedVideo: null,     // {{ uri, filename }}
  isGenerating: false,
  tasks: [],
  assets: [],
  assetsFilter: 'all',
  taskSearchQuery: '',
  taskTypeFilter: 'all',
  assetSearchQuery: '',
  taskPollTimer: null,
  // 前端缓存
  cache: {{
    tasks: {{ data: null, ts: 0 }},
    assets: {{ data: null, ts: 0 }},
    agentConvList: {{ data: null, ts: 0 }},
    convDetail: {{}},  // convId -> {{ data, ts }}
  }},
  cacheMaxAge: 60000, // 60秒缓存有效期
}};

/* ============================================================
   Utility
   ============================================================ */
function $(sel) {{ return document.querySelector(sel); }}
function $$(sel) {{ return document.querySelectorAll(sel); }}

function toast(msg, type = 'info') {{
  const icons = {{ success: '✓', error: '✕', info: 'ℹ' }};
  const container = $('#toast-container');
  const el = document.createElement('div');
  el.className = `toast toast-${{type}}`;
  el.innerHTML = `<span class="toast-icon">${{icons[type] || 'ℹ'}}</span><span>${{msg}}</span>`;
  container.appendChild(el);
  setTimeout(() => {{ el.style.opacity = '0'; el.style.transform = 'translateX(20px)'; el.style.transition = 'all 0.3s'; }}, 2800);
  setTimeout(() => el.remove(), 3200);
}}

async function api(path, body = null, method = 'POST') {{
  const opts = {{ method, headers: {{}} }};
  if (body && method === 'POST') {{
    if (body instanceof FormData) {{
      opts.body = body;
    }} else {{
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }}
  }}
  try {{
    const r = await fetch(path, opts);
    const ct = r.headers.get('content-type') || '';
    if (ct.includes('json')) return await r.json();
    return {{ success: r.ok, _raw: true, _response: r }};
  }} catch (e) {{
    toast('网络错误: ' + e.message, 'error');
    return {{ success: false, error: e.message }};
  }}
}}

function formatTime(ts) {{
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const pad = n => String(n).padStart(2, '0');
  return `${{pad(d.getMonth()+1)}}-${{pad(d.getDate())}} ${{pad(d.getHours())}}:${{pad(d.getMinutes())}}`;
}}

function renderSkeletonCards(count, isGrid) {{
  let html = '';
  for (let i = 0; i < count; i++) {{
    if (isGrid) {{
      html += `<div class="skeleton-card"><div class="skeleton-thumb"></div><div class="skeleton-body"><div class="skeleton-line medium"></div><div class="skeleton-line short"></div></div></div>`;
    }} else {{
      html += `<div class="skeleton-card" style="display:flex;align-items:center;gap:16px;padding:12px"><div style="width:64px;height:64px;border-radius:12px;flex-shrink:0" class="skeleton-thumb"></div><div style="flex:1"><div class="skeleton-line medium"></div><div class="skeleton-line short"></div><div class="skeleton-line xshort"></div></div></div>`;
    }}
  }}
  return html;
}}

/* ============================================================
   Navigation
   ============================================================ */
function switchPage(pageName) {{
  state.page = pageName;

  // Update sidebar nav items
  $$('.nav-item').forEach(el => {{
    el.classList.toggle('active', el.dataset.page === pageName);
  }});

  // Update mobile nav items
  $$('.mobile-nav-item').forEach(el => {{
    el.classList.toggle('active', el.dataset.page === pageName);
  }});

  // Update pages
  const pages = {{ inspire: '#page-inspire', generate: '#page-generate', tasks: '#page-tasks', assets: '#page-assets', agent: '#page-agent' }};
  Object.entries(pages).forEach(([name, sel]) => {{
    const el = $(sel);
    if (name === pageName) {{
      el.style.display = '';
      el.classList.add('active');
    }} else {{
      el.style.display = 'none';
      el.classList.remove('active');
    }}
  }});

  // Update header
  const titles = {{ inspire: ['灵感广场', '发现创作灵感'], generate: ['AI 创作', '描述你的想象，即刻呈现'], tasks: ['任务中心', '查看生成进度'], assets: ['资产库', '浏览已生成的作品'], agent: ['Agent 模式', '自然语言对话创作'] }};
  const [t, s] = titles[pageName] || ['', ''];
  $('#header-title').textContent = t;
  $('#header-subtitle').textContent = s;

  // Trigger data refresh (use cache by default)
  if (pageName === 'tasks') refreshTasks();
  if (pageName === 'assets') refreshAssets();
  if (pageName === 'agent') agentLoadConvList();
}}

// Sidebar nav click
$$('.nav-item').forEach(el => {{
  el.addEventListener('click', () => switchPage(el.dataset.page));
}});

// Mobile bottom nav click
$$('.mobile-nav-item').forEach(el => {{
  el.addEventListener('click', () => switchPage(el.dataset.page));
}});

/* ============================================================
   Generate Page — Type Tabs
   ============================================================ */
function switchGenType(type) {{
  state.genType = type;
  $$('.gen-type-tab').forEach(el => {{
    el.classList.toggle('active', el.dataset.type === type);
  }});

  const isVideoparse = type === 'videoparse';

  // Show/hide main generation UI vs video parser
  const promptContainer = document.querySelector('.prompt-container');
  const genOptions = $('#gen-options');
  const vpSection = $('#videoparse-section');

  if (promptContainer) promptContainer.style.display = isVideoparse ? 'none' : '';
  if (genOptions) genOptions.style.display = isVideoparse ? 'none' : '';
  if (vpSection) vpSection.style.display = isVideoparse ? '' : 'none';

  // Show/hide options
  const isImage = type === 'image';
  const isVideo = type === 'video';
  const isSpeech = type === 'speech';
  const isMimic = type === 'mimic';
  const isLipsync = type === 'lipsync';

  if (!isVideoparse) {{
    $('#model-row').style.display = (isSpeech || isLipsync) ? 'none' : '';
    $('#ratio-row').style.display = (isSpeech || isLipsync) ? 'none' : '';
    $('#duration-row').style.display = (isVideo || isMimic) ? '' : 'none';
    $('#num-images-row').style.display = isImage ? '' : 'none';
    $('#voice-row').style.display = (isSpeech || isLipsync) ? '' : 'none';
    $('#speed-row').style.display = (isSpeech || isLipsync) ? '' : 'none';
    // Advanced options visibility
    $('#adv-negative-row').style.display = isImage ? '' : 'none';
    $('#adv-seed-row').style.display = (isImage || isVideo) ? '' : 'none';
    $('#adv-strength-row').style.display = (isImage && state.uploadedImages.length > 0) ? '' : 'none';
    $('#adv-multi-ref-row').style.display = isImage ? '' : 'none';
    $('#adv-lastframe-row').style.display = isVideo ? '' : 'none';
  }}

  // Update type description
  const descs = {{
    image: '输入描述，AI 为你生成精美图片',
    video: '文字或图片驱动，生成流畅视频',
    speech: '59种音色，自然语音合成',
    mimic: '上传参考视频，AI 模仿动作',
    lipsync: '上传图片+文字，数字人开口说话',
    videoparse: '粘贴短视频链接，一键解析无水印视频',
  }};
  $('#gen-type-desc').textContent = descs[type] || '';

  // Update placeholder
  const placeholders = {{
    image: '描述你想要的画面，越详细效果越好...',
    video: '描述你想要的视频场景...',
    speech: '输入要转换为语音的文字...',
    mimic: '描述你想要的动作效果（将基于上传的视频进行模仿）...',
    lipsync: '输入数字人要说的话...',
    videoparse: '粘贴抖音/快手/小红书/B站/微博/即梦链接...',
  }};
  $('#prompt-input').placeholder = placeholders[type] || '';

  if (!isVideoparse) {{
    // Update models, ratios, preset chips
    renderModels();
    renderRatios();
    renderDurationChips();
    renderNumImagesChips();
    updateOptSummary();
  }}
}}

$$('.gen-type-tab').forEach(el => {{
  el.addEventListener('click', () => switchGenType(el.dataset.type));
}});

function escHtml(s) {{
  const d = document.createElement('div');
  d.textContent = s;
  return d.innerHTML;
}}

/* ============================================================
   Video Parser (去水印)
   ============================================================ */
(function() {{
  let vpPlatform = '';
  let vpHistory = JSON.parse(localStorage.getItem('vp_history') || '[]');

  // Platform pills
  $$('#vp-platforms .vp-platform-pill').forEach(pill => {{
    pill.addEventListener('click', () => {{
      $$('#vp-platforms .vp-platform-pill').forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      vpPlatform = pill.dataset.platform;
    }});
  }});

  // Parse button
  $('#vp-parse-btn').addEventListener('click', doVpParse);
  $('#vp-url-input').addEventListener('keydown', e => {{ if (e.key === 'Enter') doVpParse(); }});

  function doVpParse() {{
    const url = $('#vp-url-input').value.trim();
    if (!url) {{ toast('请输入视频链接', 'error'); return; }}

    const btn = $('#vp-parse-btn');
    btn.disabled = true;
    btn.textContent = '解析中...';
    $('#vp-result').style.display = 'none';

    fetch('/api/parse/video', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ url, platform: vpPlatform }})
    }})
    .then(r => r.json())
    .then(data => {{
      btn.disabled = false;
      btn.textContent = '解析';

      if (data.code === 200 && data.data) {{
        renderVpResult(data.data, url);
        addVpHistory(data.data, url);
      }} else {{
        toast(data.msg || '解析失败', 'error');
      }}
    }})
    .catch(e => {{
      btn.disabled = false;
      btn.textContent = '解析';
      toast('请求失败: ' + e.message, 'error');
    }});
  }}

  function renderVpResult(data, inputUrl) {{
    const container = $('#vp-result');
    const content = $('#vp-result-content');
    container.style.display = '';

    const platform = detectVpPlatform(inputUrl);
    const platformNames = {{ douyin:'抖音', bilibili:'B站', xiaohongshu:'小红书', kuaishou:'快手', weibo:'微博', jimeng:'即梦' }};

    let html = '<div class="vp-result-card">';

    // Cover
    if (data.cover) {{
      html += '<img class="vp-result-cover" src="' + escHtml(data.cover) + '" />';
    }}

    // Info
    html += '<div class="vp-result-info">';
    html += '<div class="vp-result-title">' + escHtml(data.title || '无标题') + '</div>';

    if (data.author && data.author.name) {{
      html += '<div class="vp-result-meta">👤 ' + escHtml(data.author.name) + '</div>';
    }}

    const platName = platformNames[platform] || platform;
    const typeIcon = data.type === 'video' ? '🎬' : (data.type === 'image_set' ? '🖼️' : '📄');
    html += '<div class="vp-result-meta">' + typeIcon + ' ' + platName + ' · ' + (data.type === 'video' ? '视频' : data.type === 'image_set' ? '图集' : data.type) + '</div>';

    // Actions
    html += '<div class="vp-result-actions">';
    if (data.url) {{
      html += '<button class="vp-btn vp-btn-primary" data-vp-url="' + escHtml(data.url) + '" onclick="window.open(this.dataset.vpUrl)">⬇️ 下载视频</button>';
    }}
    if (data.images && data.images.length) {{
      data.images.forEach((img, i) => {{
        html += '<button class="vp-btn vp-btn-secondary" data-vp-url="' + escHtml(img) + '" onclick="window.open(this.dataset.vpUrl)">🖼️ 图片' + (i+1) + '</button>';
      }});
    }}
    if (data.videos && data.videos.length > 1) {{
      data.videos.forEach((v, i) => {{
        if (v.url) {{
          html += '<button class="vp-btn vp-btn-secondary" data-vp-url="' + escHtml(v.url) + '" onclick="window.open(this.dataset.vpUrl)">📹 P' + (i+1) + '</button>';
        }}
      }});
    }}
    html += '</div></div></div>';

    // Raw JSON toggle
    html += '<details style="margin-top:8px"><summary style="font-size:12px;color:var(--text-muted);cursor:pointer">查看原始数据</summary>';
    html += '<pre style="margin-top:8px;padding:12px;background:var(--bg);border-radius:8px;font-size:12px;overflow-x:auto;max-height:300px">' + escHtml(JSON.stringify(data, null, 2)) + '</pre>';
    html += '</details>';

    content.innerHTML = html;
  }}

  function detectVpPlatform(url) {{
    const u = url.toLowerCase();
    if (u.includes('douyin') || u.includes('iesdouyin')) return 'douyin';
    if (u.includes('bilibili') || u.includes('b23.tv')) return 'bilibili';
    if (u.includes('xiaohongshu') || u.includes('xhslink') || u.includes('xhs.com')) return 'xiaohongshu';
    if (u.includes('kuaishou') || u.includes('gifshow')) return 'kuaishou';
    if (u.includes('weibo') || u.includes('t.cn')) return 'weibo';
    if (u.includes('jimeng')) return 'jimeng';
    return 'unknown';
  }}

  function addVpHistory(data, inputUrl) {{
    const platform = detectVpPlatform(inputUrl);
    vpHistory.unshift({{
      title: (data.title || '').substring(0, 60),
      cover: data.cover || '',
      platform: platform,
      url: data.url || '',
      time: Date.now()
    }});
    vpHistory = vpHistory.slice(0, 20);
    localStorage.setItem('vp_history', JSON.stringify(vpHistory));
    renderVpHistory();
  }}

  function renderVpHistory() {{
    const list = $('#vp-history-list');
    if (!vpHistory.length) {{
      list.innerHTML = '<div style="text-align:center;color:var(--text-muted);font-size:13px;padding:16px">暂无解析记录</div>';
      return;
    }}
    const platformNames = {{ douyin:'抖音', bilibili:'B站', xiaohongshu:'小红书', kuaishou:'快手', weibo:'微博', jimeng:'即梦' }};
    let html = '';
    vpHistory.forEach(item => {{
      html += '<div class="vp-history-item" data-vp-url="' + escHtml(item.url || '#') + '" onclick="window.open(this.dataset.vpUrl)">';
      if (item.cover) {{
        html += '<img class="vp-history-thumb" src="' + escHtml(item.cover) + '" />';
      }}
      html += '<div class="vp-history-info">';
      html += '<div class="vp-history-title">' + escHtml(item.title || '无标题') + '</div>';
      html += '<div class="vp-history-platform">' + (platformNames[item.platform] || item.platform) + '</div>';
      html += '</div></div>';
    }});
    list.innerHTML = html;
  }}

  // Init
  renderVpHistory();
}})();

/* ============================================================
   Options Drawer
   ============================================================ */
function toggleOptions() {{
  const drawer = $('#opt-drawer');
  const icon = $('#opt-toggle-icon');
  if (drawer.classList.contains('show')) {{
    drawer.classList.remove('show');
    icon.classList.remove('expanded');
  }} else {{
    drawer.classList.add('show');
    icon.classList.add('expanded');
  }}
}}

function updateOptSummary() {{
  const typeNames = {{ image: '图片', video: '视频', speech: '语音', mimic: '动作模仿', lipsync: '数字人', videoparse: '去水印' }};
  const typeName = typeNames[state.genType] || '图片';
  
  // Get model name
  let modelName = '';
  if (state.genType === 'image') {{
    const m = IMAGE_MODELS[state.imageModel];
    modelName = m ? m.name : state.imageModel;
  }} else if (state.genType === 'video') {{
    const m = VIDEO_MODELS[state.videoModel];
    modelName = m ? m.name : state.videoModel;
  }} else if (state.genType === 'mimic') {{
    const m = OMNI_MODELS[state.mimicModel];
    modelName = m ? m.name : state.mimicModel;
  }} else if (state.genType === 'speech') {{
    modelName = '语音合成';
  }} else if (state.genType === 'lipsync') {{
    modelName = '数字人';
  }}
  
  // Get ratio
  const ratio = state.ratio || '1:1';
  
  // Get count
  let count = '';
  if (state.genType === 'image') {{
    count = state.numImages + '张';
  }} else if (state.genType === 'video') {{
    count = state.videoDuration + 's';
  }}
  
  const parts = [typeName, modelName, ratio, count].filter(Boolean);
  const summary = $('#opt-summary');
  if (summary) summary.textContent = parts.join(' · ');
}}

/* ============================================================
   Model Cards
   ============================================================ */
function renderModels() {{
  const container = $('#model-scroll');
  let models = {{}};
  if (state.genType === 'image') models = IMAGE_MODELS;
  else if (state.genType === 'video') models = VIDEO_MODELS;
  else if (state.genType === 'mimic') models = OMNI_MODELS;
  else if (state.genType === 'lipsync') models = LIPSYNC_MODELS;

  const keys = Object.keys(models);
  if (!keys.length) {{ container.innerHTML = '<span style="color:var(--text-muted);font-size:13px;padding:8px">无可用模型</span>'; return; }}

  // Auto-select first if current is invalid
  if (!keys.includes(state.selectedModel)) {{
    state.selectedModel = keys[0];
  }}

  // Quality tag mapping by model key hints
  function getQualityTag(key) {{
    const k = key.toLowerCase();
    if (k.includes('4k') || k.includes('uhd')) return {{ text: '4K', cls: 'pro' }};
    if (k.includes('2.0t') || k.includes('20t') || k.includes('turbo')) return {{ text: '极速', cls: 'fast' }};
    if (k.includes('fast') || k.includes('quick') || k.includes('rapid')) return {{ text: '快速', cls: 'fast' }};
    if (k.includes('pro') || k.includes('master') || k.includes('hq')) return {{ text: '专业', cls: 'pro' }};
    if (k.includes('hd') || k.includes('high')) return {{ text: '高清', cls: 'hd' }};
    if (k.includes('base') || k.includes('normal') || k.includes('standard')) return {{ text: '标准', cls: 'standard' }};
    return null;
  }}

  container.innerHTML = keys.map(k => {{
    const name = typeof models[k] === 'string' ? models[k] : (models[k]?.name || k);
    const isActive = k === state.selectedModel;
    const tag = getQualityTag(k);
    const tagHtml = tag ? `<div class="mc-quality ${{tag.cls}}">${{tag.text}}</div>` : '';
    return `<div class="model-card ${{isActive ? 'active' : ''}}" data-model="${{k}}">
      ${{tagHtml}}
      <div class="mc-name">${{name}}</div>
      <div class="mc-tag">${{k}}</div>
    </div>`;
  }}).join('');

  container.querySelectorAll('.model-card').forEach(el => {{
    el.addEventListener('click', () => {{
      state.selectedModel = el.dataset.model;
      renderModels();
      updateOptSummary();
    }});
  }});
}}

/* ============================================================
   Ratio Pills
   ============================================================ */
function renderRatios() {{
  const container = $('#ratio-pills');
  const ratios = state.genType === 'image' ? IMAGE_RATIOS : VIDEO_RATIOS;

  if (!ratios.includes(state.selectedRatio)) {{
    state.selectedRatio = ratios[0];
  }}

  // Compute preview box dimensions from ratio string
  function ratioPreviewSize(r) {{
    const [w, h] = r.split(':').map(Number);
    const max = 14;
    if (w >= h) return {{ w: max, h: Math.round(max * h / w) }};
    return {{ w: Math.round(max * w / h), h: max }};
  }}

  container.innerHTML = ratios.map(r => {{
    const sz = ratioPreviewSize(r);
    const isActive = r === state.selectedRatio;
    return `<div class="ratio-pill ${{isActive ? 'active' : ''}}" data-ratio="${{r}}">
      <span class="ratio-preview" style="width:${{sz.w}}px;height:${{sz.h}}px"></span>
      <span>${{r}}</span>
    </div>`;
  }}).join('');

  container.querySelectorAll('.ratio-pill').forEach(el => {{
    el.addEventListener('click', () => {{
      state.selectedRatio = el.dataset.ratio;
      renderRatios();
      updateOptSummary();
    }});
  }});
}}

/* ============================================================
   Duration & Num-Images Preset Chips
   ============================================================ */
function renderDurationChips() {{
  const container = $('#duration-chips');
  if (!container) return;
  const options = [3, 5, 10, 15];

  container.innerHTML = options.map(v =>
    `<div class="preset-chip ${{v === state.selectedDuration ? 'active' : ''}}" data-value="${{v}}">${{v}}<span class="chip-unit">秒</span></div>`
  ).join('');

  container.querySelectorAll('.preset-chip').forEach(el => {{
    el.addEventListener('click', () => {{
      state.selectedDuration = parseInt(el.dataset.value);
      renderDurationChips();
      updateOptSummary();
    }});
  }});
}}

function renderNumImagesChips() {{
  const container = $('#num-images-chips');
  if (!container) return;
  const options = [1, 2, 4];

  container.innerHTML = options.map(v =>
    `<div class="preset-chip ${{v === state.selectedNumImages ? 'active' : ''}}" data-value="${{v}}">${{v}}<span class="chip-unit">张</span></div>`
  ).join('');

  container.querySelectorAll('.preset-chip').forEach(el => {{
    el.addEventListener('click', () => {{
      state.selectedNumImages = parseInt(el.dataset.value);
      renderNumImagesChips();
      updateOptSummary();
    }});
  }});
}}

/* ============================================================
   Voice Pills
   ============================================================ */
function renderVoices() {{
  const container = $('#voice-pills');
  if (!VOICES.length) {{ container.innerHTML = '<span style="color:var(--text-muted);font-size:12px">无可用音色</span>'; return; }}

  container.innerHTML = VOICES.map(v => {{
    const isActive = v.id === state.selectedVoice;
    const gender = (v.gender || '').toLowerCase();
    const genderIcon = gender.includes('女') || gender.includes('female') ? '👩' : (gender.includes('男') || gender.includes('male') ? '👨' : '🎙️');
    return `<div class="voice-pill ${{isActive ? 'active' : ''}}" data-voice="${{v.id}}">
      <span class="vp-gender">${{genderIcon}}</span>
      <span>${{v.name || v.id}}</span>
    </div>`;
  }}).join('');

  container.querySelectorAll('.voice-pill').forEach(el => {{
    el.addEventListener('click', () => {{
      state.selectedVoice = el.dataset.voice;
      renderVoices();
    }});
  }});
}}

/* ============================================================
   File Upload
   ============================================================ */
$('#upload-btn').addEventListener('click', () => $('#file-input').click());

$('#file-input').addEventListener('change', async (e) => {{
  const files = Array.from(e.target.files);
  if (!files.length) return;
  e.target.value = '';

  for (const file of files) {{
    toast(`上传 ${{file.name}}...`, 'info');

    const formData = new FormData();
    formData.append('file', file);

    try {{
      const resp = await fetch('/api/upload', {{ method: 'POST', body: formData }});
      const data = await resp.json();

      if (data.success && data.uri) {{
        if (file.type.startsWith('video/')) {{
          state.uploadedVideo = {{ uri: data.uri, filename: file.name }};
          toast('视频已上传', 'success');
        }} else {{
          const preview = URL.createObjectURL(file);
          state.uploadedImages.push({{ uri: data.uri, preview_url: preview, filename: file.name }});
          toast('图片已上传', 'success');
        }}
        renderImagePreviews();
      }} else {{
        toast('上传失败: ' + (data.error || '未知错误'), 'error');
      }}
    }} catch (err) {{
      toast('上传失败: ' + err.message, 'error');
    }}
  }}
}});

function renderImagePreviews() {{
  const container = $('#image-previews');
  let html = '';

  state.uploadedImages.forEach((img, idx) => {{
    html += `<div class="image-preview-item">
      <img src="${{img.preview_url}}" alt="${{img.filename}}">
      <button class="image-preview-remove" data-idx="${{idx}}">✕</button>
    </div>`;
  }});

  if (state.uploadedVideo) {{
    html += `<div class="image-preview-item">
      <div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:var(--bg);font-size:20px">🎬</div>
      <button class="image-preview-remove" data-idx="video">✕</button>
    </div>`;
  }}

  container.innerHTML = html;

  container.querySelectorAll('.image-preview-remove').forEach(btn => {{
    btn.addEventListener('click', () => {{
      if (btn.dataset.idx === 'video') {{
        state.uploadedVideo = null;
      }} else {{
        state.uploadedImages.splice(parseInt(btn.dataset.idx), 1);
      }}
      renderImagePreviews();
    }});
  }});
}}

/* ============================================================
   Submit / Generate
   ============================================================ */
$('#submit-btn').addEventListener('click', doGenerate);
$('#prompt-input').addEventListener('keydown', (e) => {{
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) doGenerate();
}});

$('#prompt-input').addEventListener('input', () => {{
  $('#char-count').textContent = $('#prompt-input').value.length;
}});

// Auto-resize textarea
$('#prompt-input').addEventListener('input', function() {{
  this.style.height = 'auto';
  this.style.height = Math.min(this.scrollHeight, 200) + 'px';
}});

async function doGenerate() {{
  if (state.isGenerating) return;
  const prompt = $('#prompt-input').value.trim();

  if (state.genType === 'speech') {{
    if (!prompt) {{ toast('请输入要转换的文字', 'error'); return; }}
    await generateSpeech(prompt);
    return;
  }}

  if (!prompt && state.uploadedImages.length === 0 && !state.uploadedVideo) {{
    toast('请输入提示词或上传参考素材', 'error');
    return;
  }}

  state.isGenerating = true;
  const btn = $('#submit-btn');
  btn.disabled = true;
  btn.innerHTML = '<div class="spinner spinner-sm" style="border-top-color:white;border-color:rgba(255,255,255,0.3)"></div>';

  try {{
    let resp;
    if (state.genType === 'image') {{
      if (state.uploadedImages.length > 0) {{
        // image-to-image: use first uploaded image
        resp = await api('/api/generate/image', {{
          prompt,
          negative_prompt: ($('#neg-prompt-input') ? $('#neg-prompt-input').value.trim() : ''),
          seed: ($('#seed-input') && $('#seed-input').value) ? parseInt($('#seed-input').value) : undefined,
          model: state.selectedModel,
          ratio: state.selectedRatio,
          num_images: state.selectedNumImages,
          image_uri: state.uploadedImages[0].uri,
          strength: ($('#strength-input') ? parseInt($('#strength-input').value) / 100 : 0.5),
        }});
      }} else {{
        resp = await api('/api/generate/image', {{
          prompt,
          negative_prompt: ($('#neg-prompt-input') ? $('#neg-prompt-input').value.trim() : ''),
          seed: ($('#seed-input') && $('#seed-input').value) ? parseInt($('#seed-input').value) : undefined,
          model: state.selectedModel,
          ratio: state.selectedRatio,
          num_images: state.selectedNumImages,
        }});
      }}
    }} else if (state.genType === 'video') {{
      const duration = state.selectedDuration;
      if (state.uploadedImages.length > 0) {{
        resp = await api('/api/generate/video', {{
          prompt,
          model: state.selectedModel,
          ratio: state.selectedRatio,
          duration,
          image_uri: state.uploadedImages[0].uri,
          last_frame_uri: state.uploadedImages.length > 1 ? state.uploadedImages[1].uri : '',
        }});
      }} else {{
        resp = await api('/api/generate/video', {{
          prompt,
          model: state.selectedModel,
          ratio: state.selectedRatio,
          duration,
        }});
      }}
    }} else if (state.genType === 'mimic') {{
      if (!state.uploadedVideo) {{
        toast('请先上传参考视频', 'error');
        state.isGenerating = false;
        btn.disabled = false;
        btn.innerHTML = getSubmitIcon();
        return;
      }}
      const duration = state.selectedDuration;
      resp = await api('/api/generate/mimic', {{
        prompt: prompt || '模仿视频中的动作',
        model: state.selectedModel,
        ratio: state.selectedRatio,
        duration,
        video_uri: state.uploadedVideo.uri,
      }});
    }} else if (state.genType === 'lipsync') {{
      if (state.uploadedImages.length === 0) {{
        toast('请先上传数字人图片', 'error');
        state.isGenerating = false;
        btn.disabled = false;
        btn.innerHTML = getSubmitIcon();
        return;
      }}
      if (!prompt) {{
        toast('请输入数字人要说的话', 'error');
        state.isGenerating = false;
        btn.disabled = false;
        btn.innerHTML = getSubmitIcon();
        return;
      }}
      resp = await api('/api/generate/lipsync', {{
        prompt,
        model: state.selectedModel,
        voice: state.selectedVoice,
        speed: parseFloat($('#speed-input').value) || 1.0,
        image_uri: state.uploadedImages[0].uri,
      }});
    }}

    if (resp && resp.success) {{
      toast('任务已提交: ' + (resp.history_id || ''), 'success');
      // Switch to tasks tab
      switchPage('tasks');
      setTimeout(refreshTasks, 500);
    }} else {{
      toast((resp && resp.error) || '提交失败', 'error');
    }}
  }} catch (e) {{
    toast('生成失败: ' + e.message, 'error');
  }} finally {{
    state.isGenerating = false;
    btn.disabled = false;
    btn.innerHTML = getSubmitIcon();
  }}
}}

function getSubmitIcon() {{
  return '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>';
}}

async function generateSpeech(text) {{
  state.isGenerating = true;
  const btn = $('#submit-btn');
  btn.disabled = true;
  btn.innerHTML = '<div class="spinner spinner-sm" style="border-top-color:white;border-color:rgba(255,255,255,0.3)"></div>';

  try {{
    const resp = await fetch('/api/generate/speech', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{
        text,
        voice_id: state.selectedVoice,
        speed: parseFloat($('#speed-input').value) || 1.0,
      }})
    }});

    if (resp.ok && resp.headers.get('content-type')?.includes('audio')) {{
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'speech.mp3';
      a.click();
      URL.revokeObjectURL(url);
      toast('语音已生成并下载', 'success');
      // Switch to tasks page to see the saved TTS entry
      setTimeout(() => {{ switchPage('tasks'); setTimeout(refreshTasks, 500); }}, 1000);
    }} else {{
      const data = await resp.json();
      toast(data.error || '语音生成失败', 'error');
    }}
  }} catch (e) {{
    toast('语音生成失败: ' + e.message, 'error');
  }} finally {{
    state.isGenerating = false;
    btn.disabled = false;
    btn.innerHTML = getSubmitIcon();
  }}
}}

/* ============================================================
   Tasks Page
   ============================================================ */
$('#refresh-tasks-btn').addEventListener('click', () => refreshTasks(true));

async function refreshTasks(force) {{
  const grid = $('#task-grid');
  const now = Date.now();
  const cached = state.cache.tasks;
  
  // 有缓存且未过期且非强制刷新，直接用缓存
  if (!force && cached.data && (now - cached.ts < state.cacheMaxAge)) {{
    renderTasksGrid(cached.data);
    return;
  }}
  
  grid.innerHTML = renderSkeletonCards(8, false);

  try {{
    const resp = await api('/api/tasks', null, 'GET');
    if (!resp.success || !resp.tasks || !resp.tasks.length) {{
      grid.innerHTML = '<div class="empty-state"><div class="empty-icon">📋</div><div class="empty-text">暂无任务</div></div>';
      updateBadge(0);
      return;
    }}
    state.cache.tasks = {{ data: resp.tasks, ts: now }};
    renderTasksGrid(resp.tasks);
  }} catch (e) {{
    grid.innerHTML = `<div class="empty-state"><div class="empty-icon">⚠️</div><div class="empty-text">加载失败: ${{e.message}}</div></div>`;
  }}
}}

function renderTasksGrid(tasks) {{
  const grid = $('#task-grid');
  state.tasks = tasks;

    // Apply search and type filters
    let filtered = tasks;
    if (state.taskTypeFilter && state.taskTypeFilter !== 'all') {{
      filtered = filtered.filter(t => t.type === state.taskTypeFilter);
    }}
    if (state.taskSearchQuery) {{
      const q = state.taskSearchQuery.toLowerCase();
      filtered = filtered.filter(t => (t.prompt || '').toLowerCase().includes(q));
    }}

    let processingCount = 0;
    state.hasProcessingTasks = false;

    if (!filtered.length) {{
      const emptyMsg = tasks.length ? '没有匹配的任务' : '暂无任务';
      grid.innerHTML = `<div class="empty-state"><div class="empty-icon">📋</div><div class="empty-text">${{emptyMsg}}</div></div>`;
      updateBadge(0);
      return;
    }}

    grid.innerHTML = filtered.map(t => {{
      const sc = t.status_code;
      const st = t.status || '';
      const statusInfo = STATUS_MAP[sc] || STATUS_MAP[st] || {{ text: st || '未知', cls: 'badge-info' }};
      const icon = TYPE_ICONS[t.type] || '📄';
      const terminalStatuses = [10, 30, 50, 'completed', 'failed', 'cancelled'];
      const isTerminal = terminalStatuses.includes(sc) || terminalStatuses.includes(st);
      const isProcessing = !isTerminal;
      if (isProcessing) {{ processingCount++; state.hasProcessingTasks = true; }}
      const prompt = t.prompt || '-';
      const time = formatTime(t.create_time || t.created_at);

      // For audio tasks, show player
      let audioHtml = '';
      if (t.type === 'speech' && t.assets && t.assets.length) {{
        const audioAsset = t.assets.find(a => a.type === 'audio');
        if (audioAsset && audioAsset.url) {{
          audioHtml = `<div class="task-audio-player"><audio controls preload="none" src="${{audioAsset.url}}"></audio></div>`;
        }}
      }}

      // Build thumbnail — use first available image/video cover
      let thumbHtml = icon;
      let thumbClickUrl = '';
      let thumbMediaType = 'image';
      try {{
        let thumbUrl = '';
        if (t.assets && t.assets.length) {{
          const imgA = t.assets.find(a => a.type === 'image' && a.url);
          const vidA = t.assets.find(a => a.type === 'video' && (a.cover_url || a.url));
          thumbUrl = (imgA && imgA.url) || (vidA && (vidA.cover_url || vidA.url)) || '';
          if (imgA && imgA.url) {{ thumbClickUrl = imgA.url; thumbMediaType = 'image'; }}
          else if (vidA && vidA.url) {{ thumbClickUrl = vidA.url; thumbMediaType = 'video'; }}
        }}
        if (!thumbUrl && t.cover) thumbUrl = t.cover;
        if (thumbUrl) {{
          const escUrl = thumbUrl.replace(/"/g, '&quot;');
          thumbHtml = `<img src="${{escUrl}}" loading="lazy" onerror="this.parentElement.innerHTML='${{icon}}'">`;
          if (!thumbClickUrl) {{ thumbClickUrl = thumbUrl; thumbMediaType = 'image'; }}
        }}
      }} catch(_e) {{}}

      const thumbClickAttr = thumbClickUrl ? `onclick="event.stopPropagation();openLightbox('${{thumbClickUrl.replace(/'/g, "\\'")}}','${{thumbMediaType}}')"` : '';

      return `<div class="task-card" data-hid="${{t.history_id}}" onclick="showTaskDetail('${{t.history_id}}')">
        <div class="task-thumb" ${{thumbClickAttr}}>${{thumbHtml}}</div>
        <div class="task-info">
          <div class="task-prompt" title="${{prompt}}">${{prompt}}</div>
          <div class="task-meta">
            <span>${{time}}</span>
            <span>${{t.model || ''}}</span>
          </div>
          ${{audioHtml}}
        </div>
        <div class="task-actions">
          <span class="badge ${{statusInfo.cls}}">${{isProcessing ? '<span class="badge-dot"></span>' : ''}}${{statusInfo.text}}</span>
          ${{isProcessing ? `<button class="btn-xs" onclick="event.stopPropagation();cancelTask('${{t.history_id}}')">取消</button>` : ''}}
        </div>
      </div>`;
    }}).join('');

    updateBadge(processingCount);

    // Auto-polling for processing tasks
    if (state.taskPollTimer) {{
      clearInterval(state.taskPollTimer);
      state.taskPollTimer = null;
    }}
    if (processingCount > 0) {{
      state.taskPollTimer = setInterval(() => {{
        if (state.page === 'tasks') {{
          refreshTasks(true);
        }} else {{
          clearInterval(state.taskPollTimer);
          state.taskPollTimer = null;
        }}
      }}, 15000);
    }}
}}

function updateBadge(count) {{
  const badge = $('#task-badge');
  const mobileBadge = $('#mobile-task-badge');
  if (count > 0) {{
    badge.style.display = '';
    badge.textContent = count;
    if (mobileBadge) {{ mobileBadge.style.display = ''; mobileBadge.textContent = count; }}
  }} else {{
    badge.style.display = 'none';
    if (mobileBadge) {{ mobileBadge.style.display = 'none'; }}
  }}
}}

async function cancelTask(historyId) {{
  const resp = await api(`/api/task/${{historyId}}/cancel`);
  if (resp.success) {{
    toast('任务已取消', 'success');
    refreshTasks();
  }} else {{
    toast(resp.error || '取消失败', 'error');
  }}
}}

/* Task Detail */
async function showTaskDetail(historyId) {{
  const overlay = $('#task-detail-overlay');
  const body = $('#task-detail-body');
  const assetsDiv = $('#task-detail-assets');
  const title = $('#task-detail-title');

  title.textContent = '任务详情';
  body.innerHTML = '<div style="text-align:center;padding:20px"><div class="spinner" style="margin:0 auto"></div></div>';
  assetsDiv.innerHTML = '';
  overlay.classList.add('show');

  // Find task from local state for prompt, model, etc.
  const localTask = (state.tasks || []).find(t => t.history_id === historyId) || {{}};
  const prompt = localTask.prompt || '';
  const model = localTask.model || '';
  const taskType = localTask.type || '';
  const createdAt = localTask.created_at || localTask.time || '';

  try {{
    const resp = await api(`/api/task/${{historyId}}`, null, 'GET');
    if (!resp.success) {{
      body.innerHTML = `<p style="color:var(--error)">${{resp.error || '查询失败'}}</p>`;
      return;
    }}

    const d = resp.data;
    const sc2 = (typeof d.status_code === 'string') ? parseInt(d.status_code) : d.status_code;
    const statusInfo = STATUS_MAP[sc2] || STATUS_MAP[d.status_code] || STATUS_MAP[d.status] || {{ text: d.status || '未知', cls: 'badge-info' }};

    // Build enhanced detail HTML
    let detailHtml = `<div class="task-detail-info">
      <div><span style="color:var(--text-muted)">状态:</span> <span class="badge ${{statusInfo.cls}}">${{statusInfo.text}}</span></div>
      <div><span style="color:var(--text-muted)">类型:</span> ${{taskType || '未知'}}</div>
      ${{model ? `<div><span style="color:var(--text-muted)">模型:</span> ${{model}}</div>` : ''}}
      ${{createdAt ? `<div><span style="color:var(--text-muted)">创建时间:</span> ${{typeof createdAt === 'string' ? createdAt : formatTime(createdAt)}}</div>` : ''}}
      ${{(d.fail_code && d.fail_code !== '0') ? `<div style="grid-column:1/-1"><span style="color:var(--text-muted)">失败原因:</span> <span style="color:var(--error)">${{d.fail_code}}</span></div>` : ''}}
    </div>`;

    // Copyable prompt box
    if (prompt) {{
      const escPrompt = prompt.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
      detailHtml += `<div class="task-detail-prompt-box" id="detail-prompt-box">
        <button class="copy-btn" onclick="navigator.clipboard.writeText('${{prompt.replace(/'/g, "\\'").replace(/\\n/g, "\\n")}}').then(()=>this.textContent='已复制!').catch(()=>this.textContent='复制失败'); setTimeout(()=>this.textContent='复制',1500)">复制</button>
        ${{escPrompt}}
      </div>`;
    }}

    // Action buttons
    detailHtml += `<div class="task-detail-actions">`;
    if (prompt) {{
      detailHtml += `<button class="btn-action primary" onclick="regenerateFromDetail('${{prompt.replace(/'/g, "\\'").replace(/\\n/g, "\\n")}}', '${{taskType}}', '${{model}}')">✨ 重新生成</button>`;
    }}
    detailHtml += `<button class="btn-action" onclick="refreshTasks(true);showTaskDetail('${{historyId}}')">🔄 刷新状态</button>`;
    detailHtml += `</div>`;

    body.innerHTML = detailHtml;

    // Build assets with download buttons
    const allAssets = (d.assets && d.assets.length) ? d.assets : (localTask.assets || []);
    if (allAssets.length) {{
      assetsDiv.innerHTML = allAssets.map((a, idx) => {{
        const url = a.url || a.image_url || a.video_url || a.audio_url || '';
        if (a.type === 'audio' || a.audio_url) {{
          const audioUrl = a.url || a.audio_url || '';
          return `<div class="task-audio-player"><audio controls preload="none" src="${{audioUrl}}"></audio>
            <a href="${{audioUrl}}" download="audio_${{historyId}}_${{idx}}.mp3" class="btn-action" style="margin-top:8px;display:inline-flex">📥 下载音频</a>
          </div>`;
        }}
        if (a.video_url || (a.type === 'video')) {{
          const vUrl = a.video_url || a.url || '';
          const cUrl = a.cover_url || '';
          return `<div>
            <div class="task-detail-asset" onclick="openLightbox('${{vUrl}}', 'video')">
              ${{cUrl ? `<img src="${{cUrl}}" alt="cover">` : '<div style="padding:40px;text-align:center">🎬</div>'}}
            </div>
            <a href="${{vUrl}}" download="video_${{historyId}}_${{idx}}.mp4" class="btn-action" style="margin-top:8px;display:inline-flex">📥 下载视频</a>
          </div>`;
        }}
        if (url || a.image_url) {{
          const iUrl = url || a.image_url;
          return `<div>
            <div class="task-detail-asset" onclick="openLightbox('${{iUrl}}', 'image')">
              <img src="${{iUrl}}" alt="generated">
            </div>
            <a href="${{iUrl}}" download="image_${{historyId}}_${{idx}}.jpg" class="btn-action" style="margin-top:8px;display:inline-flex">📥 下载图片</a>
          </div>`;
        }}
        return '';
      }}).join('');
    }} else if (d.status_code === 10 || d.status_code === 50) {{
      assetsDiv.innerHTML = '<div style="color:var(--text-muted);font-size:13px;padding:8px">无可用资产</div>';
    }} else {{
      assetsDiv.innerHTML = '<div style="color:var(--text-muted);font-size:13px;padding:8px">任务尚未完成，请稍后刷新</div>';
    }}
  }} catch (e) {{
    body.innerHTML = `<p style="color:var(--error)">请求失败: ${{e.message}}</p>`;
  }}
}}

function regenerateFromDetail(prompt, type, model) {{
  const overlay = $('#task-detail-overlay');
  overlay.classList.remove('show');
  switchPage('generate');
  // Set prompt
  const promptInput = $('#prompt-input');
  if (promptInput) promptInput.value = prompt;
  // Set type tab
  if (type) {{
    const genType = (type === 'image' || type === 'asset' || type === 'agent' || type === 'workspace') ? 'image' : type;
    switchGenType(genType);
  }}
  toast('提示词已填入，可调整后生成', 'info');
}}

$('#task-detail-close').addEventListener('click', () => {{
  $('#task-detail-overlay').classList.remove('show');
}});
$('#task-detail-overlay').addEventListener('click', (e) => {{
  if (e.target === $('#task-detail-overlay')) $('#task-detail-overlay').classList.remove('show');
}});

/* ============================================================
   Assets Page
   ============================================================ */
$('#refresh-assets-btn').addEventListener('click', () => refreshAssets(true));

$$('.filter-pill').forEach(el => {{
  el.addEventListener('click', () => {{
    state.assetsFilter = el.dataset.filter;
    $$('.filter-pill').forEach(p => p.classList.toggle('active', p === el));
    renderAssets();
  }});
}});

async function refreshAssets(force) {{
  const grid = $('#assets-grid');
  const now = Date.now();
  const cached = state.cache.assets;
  
  // 有缓存且未过期且非强制刷新，直接用缓存
  if (!force && cached.data && (now - cached.ts < state.cacheMaxAge)) {{
    state.assets = cached.data;
    renderAssets();
    return;
  }}
  
  grid.innerHTML = renderSkeletonCards(8, true);

  try {{
    const resp = await api('/api/assets', null, 'GET');
    if (!resp.success || !resp.assets || !resp.assets.length) {{
      grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1"><div class="empty-icon">🖼️</div><div class="empty-text">暂无资产</div></div>';
      return;
    }}
    state.cache.assets = {{ data: resp.assets, ts: now }};
    state.assets = resp.assets;
    renderAssets();
  }} catch (e) {{
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><div class="empty-icon">⚠️</div><div class="empty-text">加载失败: ${{e.message}}</div></div>`;
  }}
}}

function renderAssets() {{
  const grid = $('#assets-grid');
  let assets = state.assets;
  
  // Update statistics
  const totalCount = assets.length;
  const imageCount = assets.filter(a => a.type === 'image').length;
  const videoCount = assets.filter(a => a.type === 'video').length;
  const audioCount = assets.filter(a => a.type === 'audio').length;
  
  const statTotal = $('#stat-total');
  const statImage = $('#stat-image');
  const statVideo = $('#stat-video');
  const statAudio = $('#stat-audio');
  
  if (statTotal) statTotal.textContent = totalCount;
  if (statImage) statImage.textContent = imageCount;
  if (statVideo) statVideo.textContent = videoCount;
  if (statAudio) statAudio.textContent = audioCount;
  
  if (state.assetsFilter !== 'all') {{
    assets = assets.filter(a => a.type === state.assetsFilter);
  }}

  if (state.assetSearchQuery) {{
    const q = state.assetSearchQuery.toLowerCase();
    assets = assets.filter(a => (a.name || '').toLowerCase().includes(q) || (a.prompt || '').toLowerCase().includes(q));
  }}

  if (!assets.length) {{
    const emptyMsg = state.assets.length ? '没有匹配的资产' : '暂无资产';
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1"><div class="empty-icon">🖼️</div><div class="empty-text">${{emptyMsg}}</div></div>`;
    return;
  }}

  grid.innerHTML = assets.map(a => {{
    const isVideo = a.type === 'video';
    const mediaContent = isVideo
      ? `${{a.cover_url ? `<img src="${{a.cover_url}}" alt="">` : ''}}<span class="play-icon">▶</span>`
      : `<img src="${{a.url}}" alt="" loading="lazy">`;
    const clickUrl = a.url || a.cover_url || '';

    return `<div class="asset-card" onclick="openLightbox('${{clickUrl}}', '${{a.type}}')">
      <div class="asset-media">${{mediaContent}}</div>
      <div class="asset-footer">
        <span class="af-id">${{(a.history_id || '').slice(0, 12)}}</span>
        <span class="af-type">${{a.type}}</span>
      </div>
    </div>`;
  }}).join('');
}}

/* ============================================================
   Lightbox
   ============================================================ */
let currentLightboxUrl = '';
let currentLightboxType = '';

function openLightbox(url, type) {{
  if (!url) return;
  currentLightboxUrl = url;
  currentLightboxType = type;

  const lb = $('#lightbox');
  // Remove old media
  lb.querySelectorAll('img, video').forEach(el => el.remove());

  if (type === 'video') {{
    const video = document.createElement('video');
    video.src = url;
    video.controls = true;
    video.autoplay = true;
    video.loop = true;
    video.style.maxWidth = '90vw';
    video.style.maxHeight = '90vh';
    video.style.borderRadius = '12px';
    lb.insertBefore(video, lb.querySelector('.lightbox-close'));
  }} else {{
    const img = document.createElement('img');
    img.src = url;
    img.style.maxWidth = '90vw';
    img.style.maxHeight = '90vh';
    img.style.borderRadius = '12px';
    lb.insertBefore(img, lb.querySelector('.lightbox-close'));
  }}

  lb.classList.add('show');
}}

$('#lightbox-close').addEventListener('click', closeLightbox);
$('#lightbox').addEventListener('click', (e) => {{
  if (e.target === $('#lightbox')) closeLightbox();
}});

function closeLightbox() {{
  const lb = $('#lightbox');
  lb.classList.remove('show');
  lb.querySelectorAll('img, video').forEach(el => el.remove());
}}

$('#lightbox-download').addEventListener('click', () => {{
  if (currentLightboxUrl) {{
    const a = document.createElement('a');
    a.href = currentLightboxUrl;
    a.download = currentLightboxType === 'video' ? 'video.mp4' : 'image.jpg';
    a.target = '_blank';
    a.click();
  }}
}});

document.addEventListener('keydown', (e) => {{
  // Don't handle shortcuts when typing in inputs
  const tag = (e.target.tagName || '').toLowerCase();
  const isInput = tag === 'input' || tag === 'textarea' || tag === 'select' || e.target.isContentEditable;

  if (e.key === 'Escape') {{
    closeLightbox();
    closeStats();
    const detailOverlay = $('#task-detail-overlay');
    if (detailOverlay) detailOverlay.classList.remove('show');
    const agentOverlay = $('#agent-sidebar-overlay');
    if (agentOverlay && agentOverlay.classList.contains('show')) toggleAgentSidebar();
    return;
  }}

  if (!isInput) {{
    const pageMap = {{ '1': 'inspire', '2': 'agent', '3': 'generate', '4': 'tasks', '5': 'assets' }};
    if (pageMap[e.key]) {{
      e.preventDefault();
      switchPage(pageMap[e.key]);
    }}
  }}
}});

/* ============================================================
   Speed slider
   ============================================================ */
$('#speed-input').addEventListener('input', function() {{
  $('#speed-label').textContent = parseFloat(this.value).toFixed(1) + 'x';
}});

/* ============================================================
   Auto-polling
   ============================================================ */
function startPolling() {{
  // Periodic badge update (background polling even when not on tasks page)
  setInterval(async () => {{
    try {{
      const resp = await api('/api/tasks', null, 'GET');
      if (resp.success && resp.tasks) {{
        const processing = resp.tasks.filter(t => [20, 42, 45].includes(t.status_code)).length;
        updateBadge(processing);
      }}
    }} catch (e) {{}}
  }}, 15000);
}}

/* ============================================================
   Inspiration Page — 灵感广场
   ============================================================ */
// Inspiration data will be fetched from API
let INSPIRE_DATA = [];
let INSPIRE_META = null;

// Fetch real inspiration from jimeng homepage
async function fetchInspiration() {{
  try {{
    const resp = await fetch('/api/inspiration');
    if (resp.ok) {{
      const data = await resp.json();
      if (data.success && data.items) {{
        INSPIRE_DATA = data.items.filter(i => i.prompt && i.cover_url);
        if (data.meta) INSPIRE_META = data.meta;
        return;
      }}
    }}
  }} catch (e) {{
    console.log('Failed to fetch inspiration:', e);
  }}
  INSPIRE_DATA = [];
}}

function escInspireHtml(s) {{
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}

function formatLikes(n) {{
  if (!n || n <= 0) return '';
  if (n >= 10000) return (n / 10000).toFixed(1) + 'w';
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k';
  return String(n);
}}

async function renderInspire(filter) {{
  const container = $('#inspire-content');
  const q = (filter || '').toLowerCase();
  
  if (INSPIRE_DATA.length === 0) {{
    container.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-muted)">加载灵感中...</div>';
    await fetchInspiration();
  }}
  
  const items = q ? INSPIRE_DATA.filter(i => i.prompt.toLowerCase().includes(q)) : INSPIRE_DATA;
  
  if (!items.length) {{
    container.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:40px">没有匹配的灵感</div>';
    return;
  }}
  
  let html = '<div class="inspire-grid">';
  items.forEach((i, idx) => {{
    const prompt = escInspireHtml(i.prompt);
    const img = escInspireHtml(i.cover_url || '');
    const name = escInspireHtml((i.author && i.author.name) || '');
    const avatar = (i.author && i.author.avatar) || '';
    const likes = i.likes || 0;
    const likeStr = formatLikes(likes);
    
    html += `<div class="inspire-card" onclick="openInspireDetail(${{idx}})">`;
    if (img) html += `<img src="${{img}}" class="inspire-card-img" loading="lazy" onerror="this.style.display='none'">`;
    html += `<div class="inspire-card-body">`;
    html += `<div class="inspire-card-text">${{prompt}}</div>`;
    html += `<div class="inspire-card-footer">`;
    if (name) {{
      html += `<div class="inspire-card-author">`;
      if (avatar) html += `<img src="${{escInspireHtml(avatar)}}" class="inspire-card-avatar" onerror="this.style.display='none'">`;
      html += `<span class="inspire-card-name">${{name}}</span></div>`;
    }} else {{
      html += '<div></div>';
    }}
    if (likeStr) {{
      html += `<div class="inspire-card-likes"><span class="like-icon">♥</span>${{likeStr}}</div>`;
    }}
    html += `</div></div></div>`;
  }});
  html += '</div>';
  
  // Load more button
  if (INSPIRE_META && INSPIRE_META.has_more) {{
    html += '<div id="inspire-load-more" style="text-align:center;padding:20px"><button onclick="loadMoreInspire()" class="btn btn-secondary" style="padding:8px 24px">加载更多</button></div>';
  }}
  
  container.innerHTML = html;
  
  // Infinite scroll observer
  const sentinel = document.getElementById('inspire-load-more');
  if (sentinel && INSPIRE_META && INSPIRE_META.has_more) {{
    const observer = new IntersectionObserver((entries) => {{
      if (entries[0].isIntersecting && INSPIRE_META && INSPIRE_META.has_more) {{
        observer.disconnect();
        loadMoreInspire();
      }}
    }}, {{ rootMargin: '200px' }});
    observer.observe(sentinel);
  }}
}}

async function loadMoreInspire() {{
  if (!INSPIRE_META || !INSPIRE_META.has_more) return;
  try {{
    const resp = await fetch(`/api/inspiration?offset=${{INSPIRE_META.next_offset || 0}}`);
    if (resp.ok) {{
      const data = await resp.json();
      if (data.success && data.items) {{
        const seen = new Set(INSPIRE_DATA.map(i => i.id));
        const newItems = data.items.filter(i => i.prompt && i.cover_url && !seen.has(i.id));
        INSPIRE_DATA = INSPIRE_DATA.concat(newItems);
        if (data.meta) INSPIRE_META = data.meta;
        renderInspire($('#inspire-search').value || '');
      }}
    }}
  }} catch(e) {{ console.log('load more failed:', e); }}
}}

let _inspireDetailPrompt = '';

function openInspireDetail(idx) {{
  const item = INSPIRE_DATA[idx];
  if (!item) return;
  _inspireDetailPrompt = item.prompt || '';
  
  const imgEl = $('#inspire-detail-img');
  imgEl.src = item.cover_url || '';
  imgEl.style.display = item.cover_url ? 'block' : 'none';
  imgEl.onerror = () => {{ imgEl.style.display = 'none'; }};
  
  $('#inspire-detail-prompt').textContent = _inspireDetailPrompt;
  
  const avatarEl = $('#inspire-detail-avatar');
  const nameEl = $('#inspire-detail-name');
  const authorDiv = $('#inspire-detail-author');
  const authorName = (item.author && item.author.name) || '';
  const authorAvatar = (item.author && item.author.avatar) || '';
  if (authorName) {{
    authorDiv.style.display = 'flex';
    avatarEl.src = authorAvatar;
    avatarEl.style.display = authorAvatar ? 'block' : 'none';
    nameEl.textContent = authorName;
  }} else {{
    authorDiv.style.display = 'none';
  }}
  
  const likes = item.likes || 0;
  $('#inspire-detail-likes-count').textContent = likes > 10000 ? (likes/10000).toFixed(1) + 'w' : likes.toLocaleString();
  
  $('#inspire-detail-overlay').classList.add('show');
  document.body.style.overflow = 'hidden';
}}

function closeInspireDetail() {{
  $('#inspire-detail-overlay').classList.remove('show');
  document.body.style.overflow = '';
}}

function useInspireFromDetail() {{
  if (!_inspireDetailPrompt) return;
  closeInspireDetail();
  useInspire(_inspireDetailPrompt);
}}

function useInspire(text) {{
  $('#prompt-input').value = text;
  $('#char-count').textContent = text.length;
  switchPage('generate');
  toast('已填入灵感提示词', 'success');
}}

$('#inspire-search').addEventListener('input', (e) => {{
  renderInspire(e.target.value);
}});

/* ============================================================
   Init
   ============================================================ */
function init() {{
  renderModels();
  renderRatios();
  renderVoices();
  renderDurationChips();
  renderNumImagesChips();
  updateOptSummary();
  renderInspire('');
  startPolling();
  loadCredit();

  // Set initial type description
  const descs = {{
    image: '输入描述，AI 为你生成精美图片',
    video: '文字或图片驱动，生成流畅视频',
    speech: '59种音色，自然语音合成',
    mimic: '上传参考视频，AI 模仿动作',
    lipsync: '上传图片+文字，数字人开口说话',
    videoparse: '粘贴短视频链接，一键解析无水印视频',
  }};
  $('#gen-type-desc').textContent = descs[state.genType] || '';

  // Initial focus
  setTimeout(() => $('#prompt-input').focus(), 300);
}}

async function loadCredit() {{
  try {{
    const resp = await fetch('/api/credit');
    if (resp.ok) {{
      const data = await resp.json();
      if (data.success && data.credit) {{
        const el = $('#header-credit');
        const text = $('#credit-text');
        el.style.display = 'flex';
        text.textContent = `积分: ${{data.credit.total}}`;
      }}
    }}
  }} catch (e) {{
    console.log('Failed to load credit:', e);
  }}
}}

async function showCreditHistory() {{
  try {{
    const resp = await api('/api/credit_history', null, 'GET');
    if (resp.success) {{
      let html = '<div class="credit-history">';
      // Filter tabs
      html += '<div class="credit-filters">';
      html += '<button class="credit-filter active" onclick="filterCredit(null, this)">全部</button>';
      html += '<button class="credit-filter" onclick="filterCredit(2, this)">支出</button>';
      html += '<button class="credit-filter" onclick="filterCredit(1, this)">收入</button>';
      html += '</div>';
      html += '<div class="credit-records" id="credit-records-list">';
      html += renderCreditRecords(resp.records);
      html += '</div>';
      // Load more
      if (resp.has_more) {{
        html += '<div class="credit-load-more" id="credit-load-more">';
        html += '<button onclick="loadMoreCredit(\\'' + resp.cursor + '\\')">加载更多</button>';
        html += '</div>';
      }}
      html += '</div>';
      const overlay = document.getElementById('task-detail-overlay');
      const body = document.getElementById('task-detail-body');
      const title = document.getElementById('task-detail-title');
      const assetsDiv = document.getElementById('task-detail-assets');
      if (overlay && body) {{
        title.textContent = '📊 积分明细';
        body.innerHTML = html;
        if (assetsDiv) assetsDiv.innerHTML = '';
        overlay.classList.add('show');
      }}
    }}
  }} catch (e) {{
    toast('加载失败: ' + e.message, 'error');
  }}
}}

function renderCreditRecords(records) {{
  let html = '';
  const titleIcons = {{
    '图片生成': '🖼️', '视频生成': '🎬', '语音合成': '🔊',
    '动作模仿': '💃', '数字人': '🗣️', '全能引用': '🎭',
    '每日免费积分': '🎁', '积分到期清零': '⏰', '失败返还': '↩️',
  }};
  for (const r of records) {{
    const isIncome = r.history_type === 1;
    const icon = titleIcons[r.title] || (isIncome ? '📥' : '📤');
    const sign = isIncome ? '+' : '-';
    const cls = isIncome ? 'income' : 'expense';
    const source = r.trade_source === 'FREEMIUM_RECEIVE' ? ' · 每日赠送' : r.trade_source === 'REFUND' ? ' · 退还' : '';
    html += '<div class="credit-record" data-id="' + (r.history_id || '') + '">';
    html += '<span class="credit-record-icon">' + icon + '</span>';
    html += '<div class="credit-record-info">';
    html += '<div class="credit-record-prompt">' + escHtml(r.title || '') + source + '</div>';
    html += '<div class="credit-record-meta">' + (r.time_str || '') + '</div>';
    html += '</div>';
    html += '<div class="credit-record-right">';
    html += '<span class="credit-record-cost ' + cls + '">' + sign + r.amount + '</span>';
    html += '</div></div>';
  }}
  if (!records.length) html = '<div style="text-align:center;padding:40px;color:var(--text-muted)">暂无记录</div>';
  return html;
}}

async function filterCredit(type, btn) {{
  document.querySelectorAll('.credit-filter').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  const url = type ? '/api/credit_history?type=' + type : '/api/credit_history';
  try {{
    const resp = await api(url, null, 'GET');
    if (resp.success) {{
      document.getElementById('credit-records-list').innerHTML = renderCreditRecords(resp.records);
    }}
  }} catch (e) {{
    toast('加载失败', 'error');
  }}
}}

async function loadMoreCredit(cursor) {{
  try {{
    const resp = await api('/api/credit_history?cursor=' + encodeURIComponent(cursor), null, 'GET');
    if (resp.success) {{
      // 去重：跳过cursor记录（API返回的cursor是包含式的，会重复）
      const list = document.getElementById('credit-records-list');
      const existing = list.querySelectorAll('.credit-record');
      const lastId = existing.length ? existing[existing.length-1].dataset.id : '';
      let records = resp.records || [];
      if (lastId && records.length && records[0].history_id + '' === lastId) {{
        records = records.slice(1);
      }}
      if (records.length) {{
        list.insertAdjacentHTML('beforeend', renderCreditRecords(records));
      }}
      const loadMore = document.getElementById('credit-load-more');
      if (loadMore) loadMore.innerHTML = resp.has_more
        ? '<button onclick="loadMoreCredit(\\'' + resp.cursor + '\\')">加载更多</button>'
        : '<span style="color:var(--text-muted)">没有更多了</span>';
    }}
  }} catch (e) {{
    toast('加载失败', 'error');
  }}
}}

// User menu
function toggleUserMenu() {{
  const menu = document.getElementById('user-menu');
  if (menu) menu.style.display = menu.style.display === 'none' ? '' : 'none';
}}
document.addEventListener('click', (e) => {{
  if (!e.target.closest('.header-user')) {{
    const menu = document.getElementById('user-menu');
    if (menu) menu.style.display = 'none';
  }}
}});

// Login dialog
function showLoginDialog() {{
  const menu = document.getElementById('user-menu');
  if (menu) menu.style.display = 'none';
  const overlay = document.getElementById('login-overlay');
  if (overlay) overlay.classList.add('show');
  const input = document.getElementById('login-sessionid');
  if (input) input.value = '';
  const err = document.getElementById('login-error');
  if (err) err.textContent = '';
}}
function closeLoginDialog() {{
  const overlay = document.getElementById('login-overlay');
  if (overlay) overlay.classList.remove('show');
}}
async function doLogin() {{
  const input = document.getElementById('login-sessionid');
  const sid = input ? input.value.trim() : '';
  if (!sid) {{
    const err = document.getElementById('login-error');
    if (err) err.textContent = '请输入 Session ID';
    return;
  }}
  const btn = document.getElementById('login-submit');
  if (btn) {{ btn.textContent = '登录中...'; btn.disabled = true; }}
  try {{
    const resp = await fetch('/api/login', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{sessionid: sid}})
    }});
    const data = await resp.json();
    if (data.success) {{
      closeLoginDialog();
      updateUserInfo(data.user);
      loadCredit();
      showToast('登录成功', 'success');
    }} else {{
      const err = document.getElementById('login-error');
      if (err) err.textContent = data.error || '登录失败';
    }}
  }} catch (e) {{
    const err = document.getElementById('login-error');
    if (err) err.textContent = '网络错误: ' + e.message;
  }}
  if (btn) {{ btn.textContent = '登录'; btn.disabled = false; }}
}}
async function doLogout() {{
  const menu = document.getElementById('user-menu');
  if (menu) menu.style.display = 'none';
  try {{ await fetch('/api/logout', {{method: 'POST'}}); }} catch (e) {{}}
  updateUserInfo(null);
  showToast('已登出', 'info');
}}
function updateUserInfo(user) {{
  const nameEl = document.getElementById('user-name');
  if (nameEl) nameEl.textContent = (user && user.name) ? user.name : '未登录';
}}
async function loadUserInfo() {{
  try {{
    const resp = await fetch('/api/user');
    const data = await resp.json();
    if (data.success && data.user) updateUserInfo(data.user);
  }} catch (e) {{}}
}}
function showToast(msg, type) {{
  const toast = document.createElement('div');
  const bg = type === 'success' ? '#10b981' : type === 'error' ? '#ef4444' : '#6366f1';
  toast.style.cssText = 'position:fixed;bottom:80px;left:50%;transform:translateX(-50%);padding:10px 20px;border-radius:8px;font-size:14px;z-index:9999;color:#fff;background:' + bg;
  toast.textContent = msg;
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 2000);
}}

// Load user info on start
loadUserInfo();

init();


// ============================================================
// Agent Mode
// ============================================================
let AGENT_CONV_ID = null;
let AGENT_RUNNING = false;
let AGENT_MESSAGES = [];  // current conversation messages for auto-save

function agentSuggest(text) {{
  const input = $('#agent-input');
  if (input) {{ input.value = text; input.focus(); }}
}}

function toggleAgentSidebar() {{
  const sidebar = $('#agent-sidebar');
  const overlay = $('#agent-sidebar-overlay');
  if (!sidebar) return;
  const isOpen = sidebar.classList.contains('mobile-open');
  if (isOpen) {{
    sidebar.classList.remove('mobile-open');
    if (overlay) overlay.classList.remove('show');
  }} else {{
    sidebar.classList.add('mobile-open');
    if (overlay) overlay.classList.add('show');
    // Load conversation list when opening
    agentLoadConvList();
  }}
}}

function agentNewConv() {{
  AGENT_CONV_ID = null;
  AGENT_MESSAGES = [];
  const container = $('#agent-messages');
  // Remove all messages but keep welcome
  container.querySelectorAll('.agent-msg').forEach(el => el.remove());
  // Show welcome
  const welcome = $('#agent-welcome');
  if (welcome) welcome.style.display = '';
  // Deselect active conv
  document.querySelectorAll('.agent-conv-item.active').forEach(el => el.classList.remove('active'));
}}

function agentLoadConv(convId) {{
  const now = Date.now();
  const convCacheTTL = 120000; // 120秒缓存有效期
  const cached = state.cache.convDetail[convId];

  // 有缓存且未过期，直接用缓存渲染
  if (cached && (now - cached.ts < convCacheTTL)) {{
    agentRenderConv(convId, cached.data);
    return;
  }}

  fetch('/api/agent_conversations/' + convId)
    .then(r => r.json())
    .then(data => {{
      if (!data.success) return;
      const conv = data.conversation;
      // 存入缓存
      state.cache.convDetail[convId] = {{ data: conv, ts: Date.now() }};
      agentRenderConv(convId, conv);
    }});
}}

function agentRenderConv(convId, conv) {{
      AGENT_CONV_ID = convId;
      AGENT_MESSAGES = conv.messages || [];
      
      // Clear current messages
      const container = $('#agent-messages');
      container.querySelectorAll('.agent-msg').forEach(el => el.remove());
      const welcome = $('#agent-welcome');
      if (welcome) welcome.style.display = 'none';
      
      // Render messages — merge consecutive assistant messages into one bubble
      let pendingAssistant = null; // accumulate assistant messages
      
      function flushAssistant() {{
        if (!pendingAssistant) return;
        const {{ bubble, reasoningDiv }} = createAssistantBubble();
        if (pendingAssistant.reasoning) {{
          updateReasoning(reasoningDiv, pendingAssistant.reasoning);
        }}
        const textSpan = bubble.querySelector('.agent-response-text');
        if (textSpan) textSpan.textContent = pendingAssistant.text || '';
        if (pendingAssistant.images.length) {{
          const imagesDiv = bubble.querySelector('.agent-images');
          if (imagesDiv) renderAgentImages(imagesDiv, pendingAssistant.images);
        }}
        pendingAssistant = null;
      }}
      
      for (const msg of AGENT_MESSAGES) {{
        if (msg.role === 'user') {{
          flushAssistant();
          appendAgentMsg('user', msg.content);
        }} else if (msg.role === 'assistant') {{
          if (!pendingAssistant) {{
            pendingAssistant = {{ reasoning: '', text: '', images: [] }};
          }}
          // 保留最长的reasoning（第一条通常是真正的思考过程，最后一条只是总结）
          if (msg.reasoning && msg.reasoning.length > (pendingAssistant.reasoning || '').length) {{
            pendingAssistant.reasoning = msg.reasoning;
          }}
          if (msg.content) pendingAssistant.text = msg.content;
          if (msg.images && msg.images.length) pendingAssistant.images.push(...msg.images);
        }}
      }}
      flushAssistant();
      
      // Mark active in sidebar
      document.querySelectorAll('.agent-conv-item').forEach(el => {{
        el.classList.toggle('active', el.dataset.id === convId);
      }});
      
      scrollMessages();
}}

function agentSaveConv() {{
  if (!AGENT_CONV_ID && AGENT_MESSAGES.length === 0) return;
  if (!AGENT_CONV_ID) AGENT_CONV_ID = crypto.randomUUID();
  
  // 失效该对话的详情缓存，下次加载获取最新数据
  delete state.cache.convDetail[AGENT_CONV_ID];

  const title = AGENT_MESSAGES.find(m => m.role === 'user')?.content?.substring(0, 30) || '新对话';
  
  fetch('/api/agent_conversations/save', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{
      conversation_id: AGENT_CONV_ID,
      title: title,
      messages: AGENT_MESSAGES,
    }})
  }}).then(r => r.json()).then(data => {{
    if (data.success) agentLoadConvList(true);
  }});
}}

function agentLoadConvList(force) {{
  const now = Date.now();
  const cached = state.cache.agentConvList;
  
  // 有缓存且未过期且非强制刷新，直接用缓存
  if (!force && cached.data && (now - cached.ts < state.cacheMaxAge)) {{
    renderAgentConvList(cached.data);
    return;
  }}
  
  fetch('/api/agent_conversations')
    .then(r => r.json())
    .then(data => {{
      if (!data.success) return;
      state.cache.agentConvList = {{ data: data.conversations, ts: Date.now() }};
      renderAgentConvList(data.conversations);
    }});
}}

function renderAgentConvList(conversations) {{
  const list = $('#agent-conv-list');
  if (!conversations || !conversations.length) {{
    list.innerHTML = '<div class="agent-conv-empty">暂无历史对话</div>';
    return;
  }}
  list.innerHTML = '';
  for (const conv of conversations) {{
        const item = document.createElement('div');
        item.className = 'agent-conv-item' + (conv.conversation_id === AGENT_CONV_ID ? ' active' : '');
        item.dataset.id = conv.conversation_id;
        const t = conv.updated_at ? new Date(conv.updated_at * 1000) : null;
        const timeStr = t ? (t.getMonth()+1) + '/' + t.getDate() + ' ' + t.getHours().toString().padStart(2,'0') + ':' + t.getMinutes().toString().padStart(2,'0') : '';
        item.innerHTML = '<span class="conv-icon">💬</span>' +
          '<span class="conv-title">' + escapeHtml(conv.title || '新对话') + '</span>' +
          '<span class="conv-time">' + timeStr + '</span>';
        item.onclick = () => agentLoadConv(conv.conversation_id);
        list.appendChild(item);
      }}
}}

async function agentSend() {{
  const input = $('#agent-input');
  if (!input || !input.value.trim() || AGENT_RUNNING) return;
  const prompt = input.value.trim();
  input.value = '';

  // New conv if none
  if (!AGENT_CONV_ID) AGENT_CONV_ID = crypto.randomUUID();

  // Hide welcome
  const welcome = $('#agent-welcome');
  if (welcome) welcome.style.display = 'none';

  // Add user message
  appendAgentMsg('user', prompt);
  AGENT_MESSAGES.push({{ role: 'user', content: prompt }});
  AGENT_RUNNING = true;
  const sendBtn = $('#agent-send-btn');
  if (sendBtn) sendBtn.disabled = true;

  // Create assistant bubble
  const {{ bubble, reasoningDiv, toolDiv, textSpan, imagesDiv, resolvingDiv }} = createAssistantBubble();
  let reasoningText = '';
  let responseText = '';
  let responseImages = [];

  try {{
    const resp = await fetch('/api/agent_chat', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ prompt, conversation_id: AGENT_CONV_ID }})
    }});

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {{
      const {{ done, value }} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {{ stream: true }});

      while (buffer.includes('\\n\\n')) {{
        const idx = buffer.indexOf('\\n\\n');
        const eventStr = buffer.substring(0, idx);
        buffer = buffer.substring(idx + 2);
        processAgentSSE(eventStr, {{ reasoningDiv, toolDiv, textSpan, imagesDiv, resolvingDiv }},
          (t, d) => {{
            if (t === 'conversation_id') AGENT_CONV_ID = d.conversation_id;
            if (t === 'reasoning') {{ reasoningText += d.text; updateReasoning(reasoningDiv, reasoningText); }}
            if (t === 'text') {{ responseText += d.text; textSpan.textContent = responseText; scrollMessages(); }}
            if (t === 'tool_call') handleToolCall(toolDiv, d);
            if (t === 'image_pending') {{ resolvingDiv.style.display = 'flex'; resolvingDiv.innerHTML = '<span class="agent-typing"><span></span><span></span><span></span></span> 等待图片生成...'; }}
            if (t === 'images') {{ resolvingDiv.style.display = 'none'; renderAgentImages(imagesDiv, d.images); responseImages = d.images || []; }}
            if (t === 'summary') {{ const s = document.createElement('div'); s.className = 'agent-summary'; s.textContent = d.text; bubble.appendChild(s); }}
          }}
        );
      }}
    }}
  }} catch (e) {{
    textSpan.textContent = '请求失败: ' + e.message;
    textSpan.style.color = '#e74c3c';
  }}

  // Save assistant response (including reasoning)
  const savedMsg = {{ role: 'assistant', content: responseText, images: responseImages }};
  if (reasoningText) savedMsg.reasoning = reasoningText;
  AGENT_MESSAGES.push(savedMsg);
  agentSaveConv();

  AGENT_RUNNING = false;
  if (sendBtn) sendBtn.disabled = false;
  scrollMessages();
}}

function processAgentSSE(eventStr, els, callback) {{
  let eventType = 'message';
  let dataLines = [];
  for (const line of eventStr.split('\\n')) {{
    if (line.startsWith('event: ')) eventType = line.substring(7).trim();
    else if (line.startsWith('data: ')) dataLines.push(line.substring(6));
  }}
  if (!dataLines.length) return;
  try {{
    const data = JSON.parse(dataLines.join('\\n'));
    callback(eventType, data);
  }} catch (e) {{}}
}}

function appendAgentMsg(role, text) {{
  const container = $('#agent-messages');
  const div = document.createElement('div');
  div.className = 'agent-msg ' + role;
  const avatar = role === 'user' ? '👤' : '🤖';
  div.innerHTML = '<div class="agent-avatar">' + avatar + '</div>' +
    '<div class="agent-bubble">' + escapeHtml(text) + '</div>';
  container.appendChild(div);
  scrollMessages();
}}

function createAssistantBubble() {{
  const container = $('#agent-messages');
  const div = document.createElement('div');
  div.className = 'agent-msg assistant';
  const reasoningDiv = document.createElement('div');
  reasoningDiv.className = 'agent-reasoning';
  reasoningDiv.style.display = 'none';
  const toolDiv = document.createElement('div');
  toolDiv.className = 'agent-tool-call';
  toolDiv.style.display = 'none';
  const textSpan = document.createElement('span');
  textSpan.className = 'agent-response-text';
  const imagesDiv = document.createElement('div');
  imagesDiv.className = 'agent-images';
  const resolvingDiv = document.createElement('div');
  resolvingDiv.className = 'agent-resolving';
  resolvingDiv.style.display = 'none';
  const bubble = document.createElement('div');
  bubble.className = 'agent-bubble';
  bubble.appendChild(reasoningDiv);
  bubble.appendChild(toolDiv);
  bubble.appendChild(textSpan);
  bubble.appendChild(resolvingDiv);
  bubble.appendChild(imagesDiv);
  div.innerHTML = '<div class="agent-avatar">🤖</div>';
  div.appendChild(bubble);
  container.appendChild(div);
  scrollMessages();
  return {{ bubble, reasoningDiv, toolDiv, textSpan, imagesDiv, resolvingDiv }};
}}

function updateReasoning(el, text) {{
  el.style.display = 'block';
  if (!el._headerAdded) {{
    const header = document.createElement('div');
    header.className = 'agent-reasoning-header';
    header.innerHTML = '💭 <span>思考中...</span>';
    header.onclick = () => {{ el._collapsed = !el._collapsed; el.querySelector('.reasoning-body').style.display = el._collapsed ? 'none' : 'block'; }};
    el.appendChild(header);
    const body = document.createElement('div');
    body.className = 'reasoning-body';
    el.appendChild(body);
    el._headerAdded = true;
  }}
  el.querySelector('.reasoning-body').textContent = text;
  scrollMessages();
}}

function handleToolCall(el, data) {{
  el.style.display = 'block';
  if (data.status === 'start') {{
    el.innerHTML = '🔧 调用工具: <span class="tool-name">' + escapeHtml(data.name) + '</span>...';
  }} else if (data.status === 'end') {{
    el.innerHTML = '✅ 工具 <span class="tool-name">' + escapeHtml(data.name) + '</span> 执行完成';
  }}
  scrollMessages();
}}

function renderAgentImages(el, images) {{
  if (!images || !images.length) return;
  el.innerHTML = '';
  for (const img of images) {{
    const imgEl = document.createElement('img');
    imgEl.src = img.url;
    imgEl.loading = 'lazy';
    imgEl.onclick = () => openLightbox(img.url);
    el.appendChild(imgEl);
  }}
  scrollMessages();
}}

function scrollMessages() {{
  const c = $('#agent-messages');
  if (c) c.scrollTop = c.scrollHeight;
}}

function escapeHtml(s) {{
  const d = document.createElement('div');
  d.textContent = s;
  return d.innerHTML;
}}

/* ============================================================
   Task Search & Filter
   ============================================================ */
function setupTaskFilters() {{
  const searchInput = $('#task-search');
  if (searchInput) {{
    searchInput.addEventListener('input', (e) => {{
      state.taskSearchQuery = e.target.value.trim();
      renderTasksGrid(state.tasks);
    }});
  }}

  const pills = document.querySelectorAll('#task-filter-pills [data-task-filter]');
  pills.forEach(pill => {{
    pill.addEventListener('click', () => {{
      pills.forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      state.taskTypeFilter = pill.dataset.taskFilter || 'all';
      // Re-filter from original data stored in state
      renderTasksGrid(state.tasks);
    }});
  }});
}}

/* ============================================================
   Asset Search & Filter
   ============================================================ */
function setupAssetFilters() {{
  const searchInput = $('#asset-search');
  if (searchInput) {{
    searchInput.addEventListener('input', (e) => {{
      state.assetSearchQuery = e.target.value.trim();
      renderAssets();
    }});
  }}

  const pills = document.querySelectorAll('.assets-filter [data-filter]');
  pills.forEach(pill => {{
    pill.addEventListener('click', () => {{
      pills.forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      state.assetsFilter = pill.dataset.filter || 'all';
      renderAssets();
    }});
  }});
}}

/* ============================================================
   Stats Modal
   ============================================================ */
function openStats() {{
  const tasks = state.tasks || [];
  const total = tasks.length;

  // By type
  const images = tasks.filter(t => t.type === 'image').length;
  const videos = tasks.filter(t => t.type === 'video').length;
  const agent = tasks.filter(t => t.type === 'agent').length;
  const speech = tasks.filter(t => t.type === 'speech').length;

  // By status
  const completed = tasks.filter(t => [10, 40, 50].includes(t.status_code) || t.status === 'done').length;
  const failed = tasks.filter(t => [60, 70, 80].includes(t.status_code) || t.status === 'failed').length;
  const processing = tasks.filter(t => [20, 42, 45].includes(t.status_code) || t.status === 'processing').length;

  // Last 7 days bar chart
  const now = new Date();
  const dayLabels = [];
  const dayCounts = [];
  for (let i = 6; i >= 0; i--) {{
    const d = new Date(now);
    d.setDate(d.getDate() - i);
    const key = d.toISOString().slice(0, 10);
    const label = (d.getMonth() + 1) + '/' + d.getDate();
    dayLabels.push(label);
    const count = tasks.filter(t => {{
      if (!t.created_at) return false;
      const tDate = new Date(typeof t.created_at === 'number' ? t.created_at * 1000 : t.created_at);
      return tDate.toISOString().slice(0, 10) === key;
    }}).length;
    dayCounts.push(count);
  }}
  const maxCount = Math.max(...dayCounts, 1);

  const body = $('#stats-body');
  body.innerHTML = `
    <div class="stats-section">
      <div class="stats-section-title">📋 总览</div>
      <div class="stats-grid">
        <div class="stats-card"><div class="sc-value">${{total}}</div><div class="sc-label">总任务</div></div>
        <div class="stats-card"><div class="sc-value">${{completed}}</div><div class="sc-label">已完成</div></div>
        <div class="stats-card"><div class="sc-value">${{failed}}</div><div class="sc-label">失败</div></div>
        <div class="stats-card"><div class="sc-value">${{processing}}</div><div class="sc-label">处理中</div></div>
      </div>
    </div>
    <div class="stats-section">
      <div class="stats-section-title">📂 按类型</div>
      <div class="stats-grid">
        <div class="stats-card"><div class="sc-value">${{images}}</div><div class="sc-label">🎨 图片</div></div>
        <div class="stats-card"><div class="sc-value">${{videos}}</div><div class="sc-label">🎬 视频</div></div>
        <div class="stats-card"><div class="sc-value">${{agent}}</div><div class="sc-label">🤖 Agent</div></div>
        <div class="stats-card"><div class="sc-value">${{speech}}</div><div class="sc-label">🔊 语音</div></div>
      </div>
    </div>
    <div class="stats-section">
      <div class="stats-section-title">📅 近7天趋势</div>
      <div class="stats-bar-chart">
        ${{dayLabels.map((label, i) => `
          <div class="stats-bar">
            <div class="stats-bar-value">${{dayCounts[i]}}</div>
            <div class="stats-bar-fill" style="height: ${{dayCounts[i] / maxCount * 100}}%"></div>
            <div class="stats-bar-label">${{label}}</div>
          </div>
        `).join('')}}
      </div>
    </div>
  `;

  $('#stats-overlay').classList.add('show');
}}

function closeStats() {{
  const overlay = $('#stats-overlay');
  if (overlay) overlay.classList.remove('show');
}}

/* ============================================================
   Init: Setup filters on DOMContentLoaded
   ============================================================ */
document.addEventListener('DOMContentLoaded', () => {{
  setupTaskFilters();
  setupAssetFilters();
}});

// Agent input enter key + load conv list on page show
document.addEventListener('DOMContentLoaded', () => {{
  const input = $('#agent-input');
  if (input) {{
    input.addEventListener('keydown', (e) => {{
      if (e.key === 'Enter' && !e.shiftKey) {{ e.preventDefault(); agentSend(); }}
    }});
  }}
}});

// Strength slider
const sSlider = document.getElementById('strength-input');
if (sSlider) {{
  sSlider.addEventListener('input', function() {{
    const lbl = document.getElementById('strength-label');
    if (lbl) lbl.textContent = this.value + '%';
  }});
}}

// HD Upscale function
async function hdUpscale(imageUrl, prompt, model, ratio) {{
  toast('正在高清修复...', 'info');
  try {{
    const resp = await api('/api/hd_upscale', {{ image_url: imageUrl, prompt: prompt || '', model: model || 'high_aes_general_v50', ratio: ratio || '1:1' }});
    if (resp.success) {{
      toast('高清修复任务已提交', 'success');
      refreshTasks(true);
    }} else {{
      toast(resp.error || '修复失败', 'error');
    }}
  }} catch(e) {{ toast('修复失败: ' + e.message, 'error'); }}
}}

// Multi-reference upload
const multiRefAdd = document.getElementById('multi-ref-add');
if (multiRefAdd) {{
  multiRefAdd.addEventListener('click', () => {{
    const inp = document.getElementById('multi-ref-input');
    if (inp) inp.click();
  }});
}}
const multiRefInput = document.getElementById('multi-ref-input');
if (multiRefInput) {{
  multiRefInput.addEventListener('change', async (e) => {{
    for (const file of e.target.files) {{
      const r = new FileReader();
      r.onload = async (ev) => {{
        const resp = await uploadFile(file);
        if (resp && resp.uri) {{
          state.uploadedImages.push({{ uri: resp.uri, url: ev.target.result }});
          renderUploadedImages();
        }}
      }};
      r.readAsDataURL(file);
    }}
  }});
}}

// Last-frame upload
const lastFrameBox = document.getElementById('last-frame-box');
if (lastFrameBox) {{
  lastFrameBox.addEventListener('click', () => {{
    const inp = document.getElementById('last-frame-input');
    if (inp) inp.click();
  }});
}}
const lastFrameInput = document.getElementById('last-frame-input');
if (lastFrameInput) {{
  lastFrameInput.addEventListener('change', async (e) => {{
    const file = e.target.files[0];
    if (!file) return;
    const resp = await uploadFile(file);
    if (resp && resp.uri) {{
      // Add as second image (index 1 = last frame)
      if (state.uploadedImages.length < 2) {{
        state.uploadedImages.push({{ uri: resp.uri, url: URL.createObjectURL(file) }});
      }} else {{
        state.uploadedImages[1] = {{ uri: resp.uri, url: URL.createObjectURL(file) }};
      }}
      renderUploadedImages();
      toast('尾帧已设置', 'success');
    }}
  }});
}}

</script>
<!-- Login Dialog -->
<div class="login-overlay" id="login-overlay">
  <div class="login-modal">
    <div class="login-header">
      <h3>🔑 登录即梦</h3>
      <button class="login-close" onclick="closeLoginDialog()">×</button>
    </div>
    <div class="login-body">
      <p class="login-hint">输入 Session ID 登录，获取方式：</p>
      <ol class="login-steps">
        <li>打开 <a href="https://jimeng.jianying.com" target="_blank">jimeng.jianying.com</a></li>
        <li>登录后，按 F12 打开开发者工具</li>
        <li>切换到 Application → Cookies</li>
        <li>找到 <code>sessionid</code> 的值并复制</li>
      </ol>
      <div class="login-field">
        <label>Session ID</label>
        <input type="text" id="login-sessionid" placeholder="粘贴 sessionid ..." />
      </div>
      <div class="login-error" id="login-error"></div>
      <button class="login-submit" id="login-submit" onclick="doLogin()">登录</button>
    </div>
  </div>
</div>

<!-- Stats Modal -->
<div class="stats-overlay" id="stats-overlay" onclick="if(event.target===this)closeStats()">
  <div class="stats-modal">
    <div class="stats-header">
      <h3>📊 生成统计</h3>
      <button class="modal-close" onclick="closeStats()">✕</button>
    </div>
    <div id="stats-body"></div>
  </div>
</div>

<!-- Keyboard Shortcut Help -->
<div class="shortcut-help">
  <button class="shortcut-help-btn" title="快捷键帮助">?</button>
  <div class="shortcut-tooltip">
    <h4>⌨️ 快捷键</h4>
    <div class="shortcut-row"><span class="shortcut-desc">灵感</span><span class="shortcut-key">1</span></div>
    <div class="shortcut-row"><span class="shortcut-desc">Agent</span><span class="shortcut-key">2</span></div>
    <div class="shortcut-row"><span class="shortcut-desc">生成</span><span class="shortcut-key">3</span></div>
    <div class="shortcut-row"><span class="shortcut-desc">任务</span><span class="shortcut-key">4</span></div>
    <div class="shortcut-row"><span class="shortcut-desc">资产</span><span class="shortcut-key">5</span></div>
    <div class="shortcut-row"><span class="shortcut-desc">关闭弹窗</span><span class="shortcut-key">Esc</span></div>
  </div>
</div>

</body>
</html>"""


# ============================================================
# Helper: Webhook notification
# ============================================================

def _send_webhook(payload):
    """Send webhook POST in a background thread."""
    if not WEBHOOK_URL:
        return
    try:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = Request(WEBHOOK_URL, data=data, method='POST')
        req.add_header('Content-Type', 'application/json')
        urlopen(req, timeout=10)
    except Exception as e:
        sys.stderr.write(f'[WEBHOOK] Error: {e}\n')

def _notify_task_completed(task):
    """Send webhook notification for a completed task (once per history_id)."""
    if not WEBHOOK_URL:
        return
    hid = task.get('history_id', '')
    if not hid or hid in _webhook_notified:
        return
    _webhook_notified.add(hid)
    payload = {
        'event': 'task_completed',
        'history_id': hid,
        'type': task.get('type', 'image'),
        'prompt': task.get('prompt', ''),
        'assets': task.get('assets', []),
    }
    threading.Thread(target=_send_webhook, args=(payload,), daemon=True).start()

# ============================================================
# Helper: Image proxy
# ============================================================

ALLOWED_PROXY_DOMAINS = (
    '.byteimg.com',
    '.jimeng.jianying.com',
    '.jianying.com',
)

def _is_allowed_proxy_url(url):
    """Check if URL is from allowed jimeng/bytedance domains."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ''
        return any(host.endswith(d) for d in ALLOWED_PROXY_DOMAINS)
    except Exception:
        return False

def _fetch_proxy_image(url):
    """Fetch an image from an allowed URL with proper headers."""
    req = Request(url)
    # No Referer to bypass anti-hotlink protection
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36')
    req.add_header('Accept', 'image/webp,image/apng,image/*,*/*;q=0.8')
    resp = urlopen(req, timeout=15)
    content_type = resp.headers.get('Content-Type', 'image/jpeg')
    data = resp.read()
    return data, content_type

# ============================================================
# Handler
# ============================================================

class Handler(BaseHTTPRequestHandler):
    client = None  # type: JimengClient

    def log_message(self, fmt, *args):
        ts = datetime.now(BJT).strftime('%H:%M:%S')
        msg = args[0] if args else ''
        status = args[1] if len(args) > 1 else ''
        sys.stderr.write(f"[{ts}] {msg} {status}\n")

    # ---- Authentication ----

    def _check_auth(self):
        """Check authentication if JIMENG_AUTH_TOKEN is configured.
        Returns True if auth is OK, False if rejected (sends login page)."""
        if not AUTH_TOKEN:
            return True
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        # Check query param
        token = qs.get('token', [''])[0]
        if token == AUTH_TOKEN:
            return True
        # Check cookie
        cookie_header = self.headers.get('Cookie', '')
        for part in cookie_header.split(';'):
            kv = part.strip().split('=', 1)
            if len(kv) == 2 and kv[0].strip() == 'auth_token' and kv[1].strip() == AUTH_TOKEN:
                return True
        # Auth failed — show login page
        self._send_login_page()
        return False

    def _send_login_page(self):
        """Send a themed login page for token authentication."""
        login_html = '''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>即梦控制台 — 登录</title>
<style>
:root {
  --primary: #00c8ff;
  --primary-gradient: linear-gradient(135deg, #00c8ff 0%, #0090ff 100%);
  --bg: #0f1117;
  --surface: #1a1d28;
  --border: #2a2d3a;
  --text: #e4e6eb;
  --text-secondary: #8b8fa3;
  --radius-md: 12px;
  --radius-lg: 16px;
}
*, *::before, *::after { margin: 0; padding: 0; box-sizing: border-box; }
body {
  font-family: system-ui, -apple-system, 'PingFang SC', sans-serif;
  background: var(--bg);
  color: var(--text);
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
}
.login-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 40px;
  width: 380px;
  box-shadow: 0 20px 60px rgba(0,0,0,0.3);
}
.logo {
  width: 48px; height: 48px;
  border-radius: var(--radius-md);
  background: var(--primary-gradient);
  display: flex; align-items: center; justify-content: center;
  font-size: 24px; color: white; font-weight: 700;
  margin: 0 auto 20px;
}
h1 { text-align: center; font-size: 20px; margin-bottom: 6px; }
.sub { text-align: center; color: var(--text-secondary); font-size: 13px; margin-bottom: 28px; }
.field { margin-bottom: 20px; }
.field label { display: block; font-size: 13px; color: var(--text-secondary); margin-bottom: 6px; }
.field input {
  width: 100%; padding: 12px 16px; background: var(--bg); border: 1px solid var(--border);
  border-radius: var(--radius-md); color: var(--text); font-size: 14px; outline: none;
  transition: border-color 0.2s;
}
.field input:focus { border-color: var(--primary); }
.btn {
  width: 100%; padding: 12px; background: var(--primary-gradient); border: none;
  border-radius: var(--radius-md); color: white; font-size: 15px; font-weight: 600;
  cursor: pointer; transition: opacity 0.2s;
}
.btn:hover { opacity: 0.9; }
.error { color: #ef4444; font-size: 13px; text-align: center; margin-top: 12px; display: none; }
</style>
</head>
<body>
<div class="login-box">
  <div class="logo">梦</div>
  <h1>即梦控制台</h1>
  <p class="sub">请输入访问令牌以继续</p>
  <form id="login-form">
    <div class="field">
      <label>访问令牌</label>
      <input type="password" id="token" placeholder="输入 Token..." autofocus />
    </div>
    <button type="submit" class="btn">登录</button>
    <p class="error" id="err">令牌无效</p>
  </form>
</div>
<script>
document.getElementById('login-form').addEventListener('submit', function(e) {
  e.preventDefault();
  var t = document.getElementById('token').value.trim();
  if (!t) return;
  document.cookie = 'auth_token=' + t + '; path=/; max-age=86400';
  window.location.href = '/?token=' + encodeURIComponent(t);
});
</script>
</body>
</html>'''
        body = login_html.encode('utf-8')
        self.send_response(401)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    # ---- Gzip helper ----

    def _wants_gzip(self):
        """Check if client accepts gzip encoding."""
        accept = self.headers.get('Accept-Encoding', '')
        return 'gzip' in accept

    def _send_body(self, body, content_type, status=200, cache_control='no-cache'):
        """Send response body, with gzip compression if beneficial."""
        if len(body) > 500 and self._wants_gzip():
            compressed = gzip.compress(body)
            if len(compressed) < len(body):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Encoding', 'gzip')
                self.send_header('Content-Length', len(compressed))
                self.send_header('Cache-Control', cache_control)
                self.end_headers()
                self.wfile.write(compressed)
                return
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', len(body))
        self.send_header('Cache-Control', cache_control)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self._send_body(body, 'application/json; charset=utf-8', status)

    def _html(self, html, status=200):
        body = html.encode('utf-8')
        self._send_body(body, 'text/html; charset=utf-8', status)

    def _binary(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', len(data))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length))

    def _read_multipart(self):
        """Parse multipart/form-data for file uploads."""
        content_type = self.headers.get('Content-Type', '')
        if 'multipart/form-data' not in content_type:
            return None, None, None

        boundary = None
        for part in content_type.split(';'):
            part = part.strip()
            if part.startswith('boundary='):
                boundary = part[len('boundary='):].strip('"')
                break

        if not boundary:
            return None, None, None

        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length)
        boundary_bytes = boundary.encode()

        parts = raw.split(b'--' + boundary_bytes)
        filename = None
        file_data = None
        file_content_type = None

        for part in parts:
            if b'Content-Disposition' not in part:
                continue
            header_end = part.find(b'\r\n\r\n')
            if header_end == -1:
                continue
            header = part[:header_end].decode('utf-8', errors='replace')
            body = part[header_end + 4:]
            if body.endswith(b'\r\n'):
                body = body[:-2]

            if 'filename=' in header:
                # Extract filename
                fn_start = header.find('filename="')
                if fn_start >= 0:
                    fn_start += 10
                    fn_end = header.find('"', fn_start)
                    filename = header[fn_start:fn_end]
                # Extract content-type
                ct_start = header.find('Content-Type:')
                if ct_start >= 0:
                    ct_start = header.find(':', ct_start) + 1
                    ct_end = header.find('\r\n', ct_start)
                    file_content_type = header[ct_start:ct_end].strip()
                file_data = body

        return filename, file_data, file_content_type

    # ---- Routing ----

    def do_GET(self):
        path = urlparse(self.path).path

        # Health check — no auth required (used by monitoring)
        if path == '/api/health':
            return self._api_health()

        # Image proxy — auth required but handled inside
        if path == '/api/proxy':
            if not self._check_auth():
                return
            return self._api_proxy()

        # Auth check for all other routes
        if not self._check_auth():
            return

        if path == '/' or path == '':
            try:
                html = build_html()
                self._html(html)
            except Exception as e:
                self._html(f'<h1>Error building page: {e}</h1>', 500)
            return

        if path == '/api/models':
            return self._api_models()

        if path == '/api/voices':
            return self._api_voices()

        if path == '/api/tasks':
            return self._api_tasks()

        if path == '/api/assets':
            return self._api_assets()

        if path == '/api/queue':
            return self._api_queue()

        if path == '/api/credit':
            return self._api_credit()
        if path == '/api/credit_history':
            return self._api_credit_history()
        if path == '/api/user':
            return self._api_user()

        if path == '/api/inspiration':
            return self._api_inspiration()

        # /api/task/<id>
        if path.startswith('/api/task/') and not path.endswith('/cancel'):
            parts = path.split('/')
            if len(parts) >= 4:
                hid = parts[3]
                return self._api_task_status(hid)

        # Agent conversations
        if path == '/api/agent_conversations':
            return self._api_agent_conversations()
        if path.startswith('/api/agent_conversations/'):
            conv_id = path.split('/')[-1]
            return self._api_agent_conv_detail(conv_id)

        # Serve audio files
        if path.startswith('/audio/'):
            filename = path.split('/')[-1]
            filepath = os.path.join(AUDIO_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, 'rb') as f:
                    self._binary(f.read(), 'audio/mpeg')
                return
            self._json({'error': 'audio not found'}, 404)
            return

        self._json({'error': 'not found'}, 404)

    def do_POST(self):
        path = urlparse(self.path).path

        # Auth check for all POST routes
        if not self._check_auth():
            return

        try:
            if path == '/api/generate/image':
                body = self._read_body()
                return self._api_gen_image(body)

            if path == '/api/generate/video':
                body = self._read_body()
                return self._api_gen_video(body)

            if path == '/api/generate/speech':
                body = self._read_body()
                return self._api_gen_speech(body)

            if path == '/api/generate/mimic':
                body = self._read_body()
                return self._api_gen_mimic(body)

            if path == '/api/generate/lipsync':
                body = self._read_body()
                return self._api_gen_lipsync(body)

            if path == '/api/generate/omni':
                body = self._read_body()
                return self._api_gen_omni(body)

            if path == '/api/hd_upscale':
                body = self._read_body()
                return self._api_hd_upscale(body)

            if path == '/api/parse/video':
                body = self._read_body()
                return self._api_parse_video(body)

            if path == '/api/login':
                body = self._read_body()
                return self._api_login(body)
            if path == '/api/logout':
                return self._api_logout()
            if path.startswith('/api/task/') and path.endswith('/cancel'):
                parts = path.split('/')
                if len(parts) >= 4:
                    hid = parts[3]
                    return self._api_cancel(hid)

            if path == '/api/upload':
                return self._api_upload()

            if path == '/api/agent_chat':
                return self._api_agent_chat()

            if path == '/api/agent_conversations/save':
                return self._api_agent_conv_save()

        except Exception as e:
            import traceback
            traceback.print_exc()
            return self._json({'success': False, 'error': str(e)}, 500)

        self._json({'error': 'not found'}, 404)

    # ---- API Handlers ----

    def _api_gen_image(self, body):
        prompt = body.get('prompt', '')
        model = body.get('model', 'high_aes_general_v50')
        ratio = body.get('ratio', '1:1')
        num_images = body.get('num_images', 4)
        image_uri = body.get('image_uri', '')
        negative_prompt = body.get('negative_prompt', '')
        seed = body.get('seed')
        strength = body.get('strength', 0.5)

        if image_uri:
            # image-to-image
            result = image_to_image(
                self.client, image_url=image_uri, prompt=prompt,
                model=model, ratio=ratio, num_images=num_images,
                strength=strength, seed=seed,
            )
        else:
            if not prompt:
                return self._json({'success': False, 'error': '请输入提示词'})
            result = text_to_image(
                self.client, prompt=prompt, model=model, ratio=ratio,
                num_images=num_images, negative_prompt=negative_prompt,
                seed=seed,
            )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'image', prompt, model)
                _add_credit_record('image', model, hid, prompt)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', '生成失败')})

    def _api_gen_video(self, body):
        prompt = body.get('prompt', '')
        model = body.get('model', 'seedance2.0fast')
        ratio = body.get('ratio', '16:9')
        duration = body.get('duration', 5)
        image_uri = body.get('image_uri', '')
        last_frame_uri = body.get('last_frame_uri', '')

        if image_uri:
            result = image_to_video(
                self.client, image_uri=image_uri, prompt=prompt,
                model=model, duration=duration, ratio=ratio,
                last_frame_uri=last_frame_uri,
            )
        else:
            if not prompt:
                return self._json({'success': False, 'error': '请输入提示词'})
            result = text_to_video(
                self.client, prompt=prompt, model=model,
                duration=duration, ratio=ratio,
            )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'video', prompt, model)
                _add_credit_record('video', model, hid, prompt)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', '生成失败')})

    def _api_gen_speech(self, body):
        text = body.get('text', '')
        voice_id = body.get('voice_id', '')
        speed = body.get('speed', 1.0)

        if not text:
            return self._json({'success': False, 'error': '请输入文字'})

        result = generate_speech(
            self.client, text=text, voice_id=voice_id, speed=speed,
        )

        if result.get('success'):
            data = result.get('data', {})
            audio_b64 = data.get('audio_base64', '')
            audio_bytes = None
            if audio_b64:
                import base64
                audio_bytes = base64.b64decode(audio_b64)
            else:
                audio_bytes = data.get('audio_bytes')
                if isinstance(audio_bytes, str):
                    import base64
                    audio_bytes = base64.b64decode(audio_bytes)

            if audio_bytes:
                # Save audio to local file
                os.makedirs(AUDIO_DIR, exist_ok=True)
                filename = f"tts_{int(time.time())}_{hash(text) % 10000}.mp3"
                filepath = os.path.join(AUDIO_DIR, filename)
                with open(filepath, 'wb') as f:
                    f.write(audio_bytes)
                # Add to task list
                _add_task(
                    f"tts_{int(time.time())}", 'speech', text, voice_id,
                    status='completed', status_code=10,
                    assets=[{'type': 'audio', 'url': f'/audio/{filename}'}]
                )
                _add_credit_record('speech', 'default', f"tts_{int(time.time())}", text, status='completed')
                self._binary(audio_bytes, 'audio/mpeg')
                return
            return self._json({'success': False, 'error': '未获取到音频数据'})
        return self._json({'success': False, 'error': result.get('error', '语音生成失败')})

    def _api_gen_mimic(self, body):
        prompt = body.get('prompt', '模仿视频中的动作')
        model = body.get('model', 'seedance2.0fast')
        duration = body.get('duration', 5)
        ratio = body.get('ratio', '16:9')
        video_uri = body.get('video_uri', '')

        if not video_uri:
            return self._json({'success': False, 'error': '请上传参考视频'})

        result = action_mimic(
            self.client, video_path=video_uri, prompt=prompt,
            model=model, duration=duration, ratio=ratio,
        )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'mimic', prompt, model)
                _add_credit_record('mimic', model, hid, prompt)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', '动作模仿失败')})

    def _api_gen_lipsync(self, body):
        prompt = body.get('prompt', '')
        model = body.get('model', 'fast')
        voice = body.get('voice', '7597003459665072686')
        speed = body.get('speed', 1.0)
        image_uri = body.get('image_uri', '')

        if not image_uri:
            return self._json({'success': False, 'error': '请上传数字人图片'})
        if not prompt:
            return self._json({'success': False, 'error': '请输入数字人要说的话'})

        result = generate_lipsync(
            self.client, image_path="", text=prompt,
            voice_id=voice, mode=model, image_uri=image_uri,
        )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'lipsync', prompt, model)
                _add_credit_record('lipsync', 'default', hid, prompt)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', '数字人生成失败')})

    def _api_gen_omni(self, body):
        prompt = body.get('prompt', '')
        materials = body.get('materials', [])
        model = body.get('model', 'seedance2.0fast')
        duration = body.get('duration', 5)
        ratio = body.get('ratio', '16:9')

        if not materials:
            return self._json({'success': False, 'error': '至少需要一个素材'})

        result = omni_generate(
            self.client, prompt=prompt, materials=materials,
            model=model, duration=duration, ratio=ratio,
        )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'omni', prompt, model)
                _add_credit_record('omni', model, hid, prompt)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', '全能生成失败')})

    def _api_hd_upscale(self, body):
        """HD修复 — 重新生成图片在更高分辨率"""
        image_url = body.get('image_url', '')
        prompt = body.get('prompt', '')
        model = body.get('model', 'high_aes_general_v50')
        ratio = body.get('ratio', '1:1')

        if not image_url and not prompt:
            return self._json({'success': False, 'error': '需要图片URL或提示词'})

        # Use 4K resolution for HD upscale
        if image_url:
            result = image_to_image(
                self.client, image_url=image_url, prompt=prompt or '高清修复',
                model=model, ratio=ratio, num_images=1, resolution='4k',
            )
        else:
            result = text_to_image(
                self.client, prompt=prompt, model=model, ratio=ratio,
                num_images=1, resolution='4k',
            )

        if result.get('success'):
            data = result.get('data', {})
            hid = data.get('history_id', '')
            if hid:
                _add_task(hid, 'image', f'[HD] {prompt}', model)
            return self._json({
                'success': True,
                'history_id': hid,
            })
        return self._json({'success': False, 'error': result.get('error', 'HD修复失败')})

    def _api_parse_video(self, body):
        """解析短视频链接，获取无水印视频"""
        url = body.get('url', '').strip()
        platform = body.get('platform', '')

        if not url:
            return self._json({'success': False, 'error': '请输入视频链接'})

        try:
            result = parse_video_url(url, platform=platform or None)
            return self._json(result)
        except Exception as e:
            return self._json({'success': False, 'error': f'解析异常: {str(e)}'})

    def _api_tasks(self):
        """查询最近的任务列表 — 合并本地记录 + 即梦workspace API + assets API（含Agent会话）"""
        # Server-side cache: return fresh cached data if available
        cached = _get_cached('tasks', ttl=30)
        if cached is not None:
            return self._json(cached)
        try:
            # 1. 本地任务（web UI提交的）
            local_tasks = _load_tasks()
            local_map = {t.get('history_id', ''): t for t in local_tasks if t.get('history_id')}

            # 2. 即梦workspace API（普通生成任务）
            remote_tasks = []
            try:
                ws_result = list_workspaces(self.client)
                if ws_result.get('success'):
                    workspaces = ws_result.get('data', {}).get('workspaces', [])
                    for ws in workspaces:
                        wid = str(ws.get('workspace_id', 0))
                        if wid == '0':
                            continue
                        name = ws.get('name', '')
                        ct = ws.get('create_time', 0)
                        cover = ws.get('cover_image', '')
                        # 如果本地已有此任务，用本地的详细信息
                        if wid in local_map:
                            remote_tasks.append(local_map[wid])
                        else:
                            remote_tasks.append({
                                'history_id': wid,
                                'prompt': name,
                                'type': 'workspace',
                                'status': 'completed',
                                'status_code': 50,
                                'time': format_time(ct / 1000) if ct > 1e12 else format_time(ct),
                                'timestamp': ct,
                                'assets': [{'type': 'image', 'url': cover}] if cover else [],
                                'cover': cover,
                            })
            except Exception:
                pass

            # 2.5 即梦assets API（Agent会话 type=10）
            cover_cache = _load_cover_cache()
            cache_changed = False
            try:
                from jimeng_client.assets import list_assets, get_download_urls, _extract_agent_images
                assets_result = list_assets(self.client, count=50)
                if assets_result.get('success'):
                    asset_list = assets_result.get('data', {}).get('asset_list', [])
                    # 先建立 history_id → cover_url 的映射（用于后续填充缺失封面）
                    hid_to_cover = {}
                    for a in asset_list:
                        if a.get('type') == 1:
                            image = a.get('image', {})
                            for it in image.get('item_list', []):
                                ca = it.get('common_attr', {})
                                cover_map = ca.get('cover_url_map', {})
                                cover = cover_map.get('1080', '') or ca.get('cover_url', '')
                                if cover:
                                    aid_key = str(a.get('id', ''))
                                    hid_to_cover[aid_key] = cover
                                    break
                    existing_ids = {t.get('history_id') for t in remote_tasks}
                    for a in asset_list:
                        aid = str(a.get('id', ''))
                        if not aid or aid in existing_ids:
                            continue
                        atype = a.get('type', 0)
                        ct = a.get('create_time', 0)
                        # 尝试获取封面和提示词
                        cover = ''
                        prompt = a.get('name', '') or ''
                        if atype == 10:
                            # Agent会话：从conversation mapping中提取prompt和生成任务history_id
                            try:
                                acs = a.get('agent_conversation_session', {})
                                cs = acs.get('conversation_session', {})
                                if not prompt:
                                    prompt = cs.get('title', '')
                                mapping = cs.get('mapping', {})
                                if mapping:
                                    # 提取用户prompt
                                    for mid, m in mapping.items():
                                        role = m.get('author', {}).get('role', '')
                                        if role == 'user':
                                            parts = m.get('content', {}).get('content_parts', [])
                                            for p in parts:
                                                t = p.get('text', '')
                                                if t and len(t) > 5:
                                                    prompt = t[:200]
                                                    break
                                            if prompt:
                                                break
                                    # 提取生成任务的history_id并查找封面
                                    refs = _extract_agent_images(mapping)
                                    for ref in refs:
                                        gen_hid = ref.get('history_id', '')
                                        if not gen_hid:
                                            continue
                                        # 先查内存映射
                                        if gen_hid in hid_to_cover:
                                            cover = hid_to_cover[gen_hid]
                                            break
                                        # 再查本地缓存
                                        if gen_hid in cover_cache:
                                            cover = cover_cache[gen_hid]
                                            break
                                        # 最后调API获取（仅未缓存的）
                                        try:
                                            sr = get_status(self.client, gen_hid)
                                            if sr.get('success'):
                                                sd = sr.get('data', {})
                                                for si in sd.get('item_list', []):
                                                    simg = si.get('image', {})
                                                    slarge = simg.get('large_images', [])
                                                    if slarge:
                                                        cover = slarge[0].get('image_url', '')
                                                        break
                                                    surls = simg.get('url_list', [])
                                                    if surls:
                                                        cover = surls[0]
                                                        break
                                                if cover:
                                                    cover_cache[gen_hid] = cover
                                                    cache_changed = True
                                                    break
                                        except Exception:
                                            pass
                            except Exception:
                                pass
                        elif atype == 1:
                            # 普通图片资产，提取封面
                            try:
                                urls = get_download_urls(a)
                                if urls:
                                    # 优先取1080分辨率
                                    for u in urls:
                                        if isinstance(u, dict) and u.get('resolution') == '1080':
                                            cover = u.get('url', '')
                                            break
                                    if not cover and urls:
                                        cover = urls[0].get('url', '') if isinstance(urls[0], dict) else ''
                            except Exception:
                                pass
                        remote_tasks.append({
                            'history_id': aid,
                            'prompt': prompt or f'任务 {aid}',
                            'type': 'agent' if atype == 10 else 'asset',
                            'status': 'completed',
                            'status_code': 50,
                            'time': format_time(ct / 1000) if ct > 1e12 else format_time(ct) if ct else '',
                            'timestamp': ct,
                            'assets': [{'type': 'image', 'url': cover}] if cover else [],
                            'cover': cover,
                        })
                    # 回填workspace任务的缺失封面
                    for t in remote_tasks:
                        if t.get('type') == 'workspace' and not t.get('cover'):
                            wid = t.get('history_id', '')
                            if wid in hid_to_cover:
                                t['cover'] = hid_to_cover[wid]
                                t['assets'] = [{'type': 'image', 'url': hid_to_cover[wid]}]
            except Exception:
                pass
            if cache_changed:
                _save_cover_cache(cover_cache)
            # 3. 合并：远程 + 本地未在远程中的
            remote_ids = {t.get('history_id') for t in remote_tasks}
            for t in local_tasks:
                hid = t.get('history_id', '')
                if hid and hid not in remote_ids:
                    remote_tasks.append(t)

            # 按时间倒序
            remote_tasks.sort(key=lambda t: t.get('timestamp', 0), reverse=True)

            # 4. 对processing状态的任务实时轮询
            changed = False
            for t in remote_tasks:
                if t.get('status') in ('processing', 'post_processing', 'finalizing'):
                    hid = t.get('history_id', '')
                    if hid and not hid.startswith('tts_'):
                        try:
                            result = get_status(self.client, hid)
                            if result.get('success'):
                                d = result.get('data', {})
                                sc = d.get('status_code', 0)
                                if sc in (10, 50):
                                    t['status'] = 'completed'
                                    t['status_code'] = sc
                                    items = d.get('item_list', [])
                                    new_assets = []
                                    for item in items:
                                        gen = item.get('gen_result_data', {})
                                        video_list = gen.get('video', {}).get('video_list', [])
                                        if video_list:
                                            url = video_list[0].get('main_url', '') or video_list[0].get('url', '')
                                            if url:
                                                new_assets.append({'type': 'video', 'url': url})
                                                continue
                                        img = item.get('image', {})
                                        large_imgs = img.get('large_images', [])
                                        if large_imgs:
                                            url = large_imgs[0].get('image_url', '')
                                            if url:
                                                new_assets.append({'type': 'image', 'url': url})
                                                continue
                                        url_list = img.get('url_list', [])
                                        if url_list:
                                            new_assets.append({'type': 'image', 'url': url_list[0]})
                                    if new_assets:
                                        t['assets'] = new_assets
                                    changed = True
                                    # Webhook: notify on task completion
                                    _notify_task_completed(t)
                                elif sc == 30:
                                    t['status'] = 'failed'
                                    t['status_code'] = 30
                                    changed = True
                                else:
                                    t['status_code'] = sc
                        except Exception:
                            pass
            if changed:
                _save_tasks([t for t in remote_tasks if t.get('history_id') in local_map])
            # Flush any dirty cover cache to disk (debounced)
            _flush_cover_cache()
            resp_data = {'success': True, 'tasks': remote_tasks}
            _set_cached('tasks', resp_data)
            return self._json(resp_data)
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_task_status(self, history_id):
        """查询单个任务状态 + 资产"""
        try:
            result = get_status(self.client, history_id)
            if result.get('success'):
                return self._json({'success': True, 'data': result.get('data', {})})
            return self._json({'success': False, 'error': result.get('error', '查询失败')})
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_cancel(self, history_id):
        try:
            result = cancel(self.client, history_id)
            # Update local task store
            tasks = _load_tasks()
            for t in tasks:
                if t.get('history_id') == history_id:
                    t['status'] = 'cancelled'
                    t['status_code'] = 30
                    break
            _save_tasks(tasks)
            _update_credit_status(history_id, 'cancelled')
            return self._json(result)
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_assets(self):
        """查询已完成的资产 — 支持type=1(图片)和type=10(Agent会话)"""
        # Server-side cache: return fresh cached data if available
        cached = _get_cached('assets', ttl=30)
        if cached is not None:
            return self._json(cached)
        try:
            result = list_assets(self.client, asset_type='all', count=48)
            if not result.get('success'):
                return self._json({'success': True, 'assets': []})

            data = result.get('data', {})
            asset_list = data.get('asset_list', [])
            assets = []
            cover_cache = _load_cover_cache()

            seen_hids = set()
            for asset in asset_list:
                hid = asset.get('id', asset.get('history_id', ''))
                if hid in seen_hids:
                    continue
                seen_hids.add(hid)

                ct = asset.get('create_time') or asset.get('created_time') or 0
                try:
                    ct = float(ct) if ct else 0
                    if ct > 1e12:
                        ct = ct / 1000
                except (TypeError, ValueError):
                    ct = 0
                time_str = format_time(ct) if ct else ''

                atype = asset.get('type', 0)
                try:
                    urls = get_download_urls(asset)
                except Exception:
                    urls = []

                # 提取描述和封面
                desc = ''
                cover = ''
                if atype == 1:
                    img = asset.get('image', {})
                    items = img.get('item_list', [])
                    if items:
                        ca = items[0].get('common_attr', {})
                        desc = ca.get('description', '')
                        cover = ca.get('cover_url', '')
                elif atype == 10:
                    acs = asset.get('agent_conversation_session') or {}
                    cs = acs.get('conversation_session') or {}
                    desc = cs.get('title', '')
                    # 从缓存获取封面，避免逐个调get_status
                    try:
                        from jimeng_client.assets import _extract_agent_images
                        mapping = cs.get('mapping', {})
                        if mapping:
                            refs = _extract_agent_images(mapping)
                            for ref in refs:
                                gen_hid = ref.get('history_id', '')
                                if gen_hid and gen_hid in cover_cache:
                                    cover = cover_cache[gen_hid]
                                    break
                                elif gen_hid:
                                    # 缓存未命中才调API
                                    try:
                                        from jimeng_client.tasks import get_status as _gs
                                        st = _gs(self.client, gen_hid)
                                        if st and st.get('success'):
                                            sd = st.get('data') or {}
                                            for item in (sd.get('item_list') or []):
                                                img = (item or {}).get('image') or {}
                                                large = img.get('large_images') or []
                                                if large:
                                                    cover = large[0].get('image_url', '')
                                                    break
                                                surls = img.get('url_list') or []
                                                if surls:
                                                    cover = surls[0]
                                                    break
                                            if cover:
                                                cover_cache[gen_hid] = cover
                                                _save_cover_cache(cover_cache)
                                                break
                                    except Exception:
                                        pass
                    except Exception:
                        pass
                    if cover:
                        urls = [{'type': 'image', 'url': cover}]
                    else:
                        urls = []

                url = urls[0].get('url', '') if urls else ''
                url_type = urls[0].get('type', 'image') if urls else 'image'

                # 没有URL但有cover，用cover
                if not url and cover:
                    url = cover
                    url_type = 'image'

                if not url:
                    continue

                assets.append({
                    'url': url,
                    'type': url_type,
                    'history_id': hid,
                    'time': time_str,
                    'desc': desc,
                    'asset_type': atype,
                    'url_count': len(urls),
                })

            _flush_cover_cache()
            resp_data = {'success': True, 'assets': assets}
            _set_cached('assets', resp_data)
            return self._json(resp_data)
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_queue(self):
        """查询队列信息"""
        return self._json({'success': True, 'data': {}})

    def _api_user(self):
        try:
            from jimeng_client.session import _load_config
            config = _load_config()
            sid = config.get('session_id', '')
            name = config.get('user_name', '')
            if sid:
                self._json({'success': True, 'user': {'name': name or '已登录用户', 'session': sid[:8] + '...'}})
            else:
                self._json({'success': True, 'user': None})
        except Exception as e:
            self._json({'success': True, 'user': None})

    def _api_login(self, body):
        try:
            sid = body.get('sessionid', '').strip()
            if not sid:
                return self._json({'success': False, 'error': '请输入Session ID'})
            self.client.set_session_id(sid)
            r = self.client.signed_post('/commerce/v1/benefits/user_credit', {})
            if r.get('ret') == '0':
                self._json({'success': True, 'user': {'name': '已登录用户', 'session': sid[:8] + '...'}})
            else:
                self._json({'success': False, 'error': 'Session无效或已过期'})
        except Exception as e:
            self._json({'success': False, 'error': str(e)})

    def _api_logout(self):
        try:
            from jimeng_client.session import save_session
            save_session('')
            self.client.session_id = ''
            self._json({'success': True})
        except Exception as e:
            self._json({'success': False, 'error': str(e)})

    def _api_credit(self):
        """查询积分信息"""
        try:
            r = self.client.signed_post('/commerce/v1/benefits/user_credit', {})
            if r.get('ret') == '0':
                data = r.get('data', {})
                credit = data.get('credit', {})
                return self._json({
                    'success': True,
                    'credit': {
                        'gift': credit.get('gift_credit', 0),
                        'purchase': credit.get('purchase_credit', 0),
                        'vip': credit.get('vip_credit', 0),
                        'total': credit.get('gift_credit', 0) + credit.get('purchase_credit', 0) + credit.get('vip_credit', 0),
                    }
                })
            return self._json({'success': False, 'error': r.get('errmsg', '未知错误')})
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_credit_history(self):
        """获取积分消耗历史 - 调用即梦官方API"""
        try:
            # Get query params
            history_type = None
            cursor = '0'
            count = 20
            if '?' in self.path:
                from urllib.parse import unquote
                qs = self.path.split('?', 1)[1]
                for p in qs.split('&'):
                    k, _, v = p.partition('=')
                    v = unquote(v) if v else v
                    if k == 'type' and v:
                        history_type = int(v)
                    elif k == 'cursor' and v:
                        cursor = v
                    elif k == 'count' and v:
                        count = int(v)
                    elif k == 'count' and v:
                        count = int(v)

            result = get_credit_history(self.client, history_type=history_type, count=count, cursor=cursor)
            if not result.get('success'):
                return self._json({'success': False, 'error': result.get('error', '查询失败')})

            records = result.get('records', [])
            # Calculate totals from current page
            spent = sum(r.get('amount', 0) for r in records if r.get('history_type') == 2)
            income = sum(r.get('amount', 0) for r in records if r.get('history_type') == 1)

            return self._json({
                'success': True,
                'records': records,
                'has_more': result.get('has_more', False),
                'cursor': result.get('cursor', ''),
                'summary': {
                    'page_spent': spent,
                    'page_income': income,
                    'total_records': len(records),
                }
            })
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_inspiration(self):
        """获取灵感内容 - 调用即梦真实API"""
        try:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            offset = int(qs.get('offset', ['0'])[0])
            items, meta = get_explore_feed(self.client, offset=offset)
            if items:
                # 按id去重
                seen = set()
                unique = []
                for item in items:
                    if item['id'] not in seen:
                        seen.add(item['id'])
                        unique.append(item)
                return self._json({'success': True, 'items': unique, 'meta': meta})
        except Exception as e:
            print(f'[INSPIRATION ERROR] {e}')
        # Fallback
        return self._json({'success': True, 'items': [
            {'id': 'f1', 'type': 'image', 'prompt': '梦幻花园，花朵绽放，蝴蝶飞舞，水彩风格', 'cover_url': '', 'author': {'name': '', 'avatar': ''}, 'likes': 0},
            {'id': 'f2', 'type': 'image', 'prompt': '中世纪城堡矗立在悬崖边，夕阳余晖，史诗级构图', 'cover_url': '', 'author': {'name': '', 'avatar': ''}, 'likes': 0},
            {'id': 'f3', 'type': 'image', 'prompt': '赛博朋克城市夜景，霓虹灯倒映在雨水中', 'cover_url': '', 'author': {'name': '', 'avatar': ''}, 'likes': 0},
        ], 'meta': {'has_more': False}})

    def _api_proxy(self):
        """Proxy image requests from jimeng/bytedance domains."""
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        url = qs.get('url', [''])[0]
        if not url:
            return self._json({'error': 'missing url parameter'}, 400)
        if not _is_allowed_proxy_url(url):
            return self._json({'error': 'URL domain not allowed'}, 403)
        try:
            data, content_type = _fetch_proxy_image(url)
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', len(data))
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.end_headers()
            self.wfile.write(data)
        except HTTPError as e:
            self._json({'error': f'upstream error: {e.code}'}, 502)
        except (URLError, Exception) as e:
            self._json({'error': f'proxy error: {e}'}, 502)

    def _api_health(self):
        """Health check endpoint — no auth required."""
        uptime = int(time.time() - _SERVER_START_TIME)
        # Check session validity
        session_valid = False
        username = ''
        credits = 0
        if self.client:
            try:
                from jimeng_client.session import _load_config
                config = _load_config()
                sid = config.get('session_id', '')
                name = config.get('user_name', '')
                if sid:
                    session_valid = True
                    username = name or ''
                    # Try to get credit balance
                    try:
                        r = self.client.signed_post('/commerce/v1/benefits/user_credit', {})
                        if r.get('ret') == '0':
                            credit = r.get('data', {}).get('credit', {})
                            credits = credit.get('gift_credit', 0) + credit.get('purchase_credit', 0) + credit.get('vip_credit', 0)
                    except Exception:
                        pass
            except Exception:
                pass
        # Count cached tasks and assets
        tasks = _load_tasks()
        tasks_cached = len(tasks)
        assets_cached = 0
        try:
            assets_cached = len(_load_cover_cache())
        except Exception:
            pass
        self._json({
            'status': 'ok',
            'uptime_seconds': uptime,
            'session_valid': session_valid,
            'username': username,
            'credits': credits,
            'version': '1.8.0',
            'tasks_cached': tasks_cached,
            'assets_cached': assets_cached,
        })

    def _api_models(self):
        return self._json({
            'success': True,
            'models': {
                'image': {k: (v if isinstance(v, str) else v.get('name', k)) for k, v in IMAGE_MODELS.items()},
                'video': {k: (v.get('name', k) if isinstance(v, dict) else v) for k, v in VIDEO_MODELS.items()},
                'omni': {k: (v.get('name', k) if isinstance(v, dict) else v) for k, v in OMNI_MODELS.items()},
                'lipsync': {k: (v.get('name', k) if isinstance(v, dict) else v) for k, v in LIPSYNC_MODELS.items()},
                'tts': [{'id': v.get('id', ''), 'name': v.get('name', '')} for v in VOICE_LIST[:20]],
            }
        })

    def _api_voices(self):
        voices = []
        for v in VOICE_LIST:
            voices.append({
                'id': v.get('id', ''),
                'name': v.get('name', ''),
                'gender': v.get('tags', {}).get('gender', ''),
            })
        return self._json({'success': True, 'voices': voices})

    def _api_upload(self):
        """Handle multipart file upload."""
        filename, file_data, content_type = self._read_multipart()
        if not file_data:
            return self._json({'success': False, 'error': '未收到文件'}, 400)

        try:
            if content_type and content_type.startswith('video/'):
                result = upload_video_from_buffer(self.client, file_data, filename or 'video.mp4')
            else:
                result = upload_image_from_buffer(self.client, file_data, filename or 'image.jpg')

            if result.get('success'):
                data = result.get('data', {})
                return self._json({
                    'success': True,
                    'uri': data.get('image_uri', '') or data.get('uri', ''),
                })
            return self._json({'success': False, 'error': result.get('error', '上传失败')})
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_agent_chat(self):
        """Agent模式SSE流式对话"""
        body = self._read_body()
        prompt = body.get('prompt', '')
        conversation_id = body.get('conversation_id', '')
        skill = body.get('skill', '')

        if not prompt:
            return self._json({'success': False, 'error': 'prompt required'}, 400)

        # SSE响应头
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'keep-alive')
        self.send_header('X-Accel-Buffering', 'no')
        self.end_headers()

        history_ids = []

        def send_sse(event_type, data):
            try:
                payload = json.dumps(data, ensure_ascii=False)
                msg = "event: " + event_type + "\ndata: " + payload + "\n\n"
                self.wfile.write(msg.encode('utf-8'))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        try:
            from jimeng_client.agent import agent_chat_stream, resolve_image_urls

            for ev in agent_chat_stream(self.client, prompt,
                                         conversation_id=conversation_id or None,
                                         skill=skill or None):
                t = ev.get('type')

                if t == 'conversation_id':
                    send_sse('conversation_id', {'conversation_id': ev['conversation_id']})
                elif t == 'reasoning':
                    send_sse('reasoning', {'text': ev['text']})
                elif t == 'text':
                    send_sse('text', {'text': ev['text']})
                elif t == 'tool_call_start':
                    send_sse('tool_call', {'status': 'start', 'name': ev.get('name', '')})
                elif t == 'tool_call_delta':
                    send_sse('tool_call', {'status': 'delta', 'text': ev.get('text', '')})
                elif t == 'tool_call_end':
                    send_sse('tool_call', {'status': 'end', 'name': ev.get('name', ''),
                                           'arguments': ev.get('arguments', {})})
                elif t == 'image_pending':
                    hid = ev.get('history_id', '')
                    if hid:
                        history_ids.append(hid)
                    send_sse('image_pending', {'history_id': hid})
                elif t == 'history_ids':
                    history_ids.extend(ev.get('history_ids', []))
                elif t == 'summary':
                    send_sse('summary', {'text': ev.get('text', '')})
                elif t == 'status':
                    send_sse('status', {'status': ev['status']})
                elif t == 'error':
                    send_sse('error', {'error': ev.get('error', '')})
                elif t == 'done':
                    break

            # 解析图片URL
            if history_ids:
                send_sse('resolving_images', {'count': len(history_ids)})
                import time as _t
                for _attempt in range(12):
                    urls = resolve_image_urls(self.client, history_ids)
                    if urls:
                        send_sse('images', {'images': urls})
                        break
                    _t.sleep(5)
                else:
                    send_sse('images', {'images': [], 'note': 'timeout'})

            send_sse('done', {})

        except Exception as e:
            import traceback
            traceback.print_exc()
            send_sse('error', {'error': str(e)})

    def _api_agent_conversations(self):
        """列出Agent对话历史 — 合并本地保存 + 即梦API(type=10 Agent会话)"""
        # Server-side cache: return fresh cached data if available
        cached = _get_cached('agent_convs', ttl=30)
        if cached is not None:
            return self._json(cached)
        try:
            convs = _load_agent_conversations()
            local_ids = {c.get('conversation_id') for c in convs}
            
            # 从即梦API获取Agent会话(type=10)
            try:
                result = list_assets(self.client, asset_type='all', count=48)
                if result.get('success'):
                    for asset in result.get('data', {}).get('asset_list', []):
                        if asset.get('type') != 10:
                            continue
                        acs = asset.get('agent_conversation_session') or {}
                        cs = acs.get('conversation_session') or {}
                        conv_id = cs.get('conversation_id', '')
                        if not conv_id or conv_id in local_ids:
                            continue
                        # 提取history_ids用于获取图片
                        mapping = cs.get('mapping') or {}
                        history_ids = []
                        for mid, m in mapping.items():
                            content = (m or {}).get('content') or {}
                            for p in content.get('content_parts') or []:
                                text = p.get('text', '')
                                if len(text) > 50:
                                    try:
                                        outer = json.loads(text)
                                        inner_str = outer.get('data', '{}')
                                        if isinstance(inner_str, str):
                                            inner = json.loads(inner_str)
                                        else:
                                            inner = inner_str
                                        hid = (inner.get('data') or {}).get('history_id', '')
                                        if hid:
                                            history_ids.append(hid)
                                    except:
                                        pass
                        
                        ct = asset.get('create_time') or asset.get('created_time') or 0
                        try:
                            ct = float(ct) / 1000 if ct > 1e12 else float(ct)
                        except:
                            ct = 0
                        
                        convs.append({
                            'conversation_id': conv_id,
                            'title': cs.get('title', '对话'),
                            'updated_at': ct,
                            'source': 'jimeng',
                            'history_ids': history_ids,
                        })
                        local_ids.add(conv_id)
            except Exception:
                pass
            
            # 按时间倒序
            convs.sort(key=lambda c: c.get('updated_at', 0), reverse=True)
            resp_data = {'success': True, 'conversations': convs}
            _set_cached('agent_convs', resp_data)
            return self._json(resp_data)
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_agent_conv_detail(self, conv_id):
        """获取Agent对话详情"""
        try:
            # 1. 先查本地
            convs = _load_agent_conversations()
            for c in convs:
                if c.get('conversation_id') == conv_id:
                    conv_dir = _get_agent_conv_dir()
                    conv_file = os.path.join(conv_dir, f'{conv_id}.json')
                    if os.path.exists(conv_file):
                        with open(conv_file, 'r') as f:
                            return self._json({'success': True, 'conversation': json.load(f)})
                    return self._json({'success': True, 'conversation': c})
            
            # 2. 从即梦API获取(type=10 assets)
            try:
                result = list_assets(self.client, asset_type='all', count=48)
                if result.get('success'):
                    for asset in result.get('data', {}).get('asset_list', []):
                        if asset.get('type') != 10:
                            continue
                        acs = asset.get('agent_conversation_session') or {}
                        cs = acs.get('conversation_session') or {}
                        if cs.get('conversation_id') != conv_id:
                            continue
                        # 从mapping重建对话，按create_time排序
                        mapping = cs.get('mapping') or {}
                        messages = []
                        sorted_items = sorted(mapping.items(), key=lambda x: (x[1] or {}).get('create_time', 0))
                        for mid, m in sorted_items:
                            author = (m or {}).get('author') or {}
                            content = (m or {}).get('content') or {}
                            role = author.get('role', '')
                            reasoning = content.get('reasoning_content', '')
                            cp = content.get('content_parts') or []
                            for p in cp:
                                text = p.get('text', '')
                                if not text:
                                    continue
                                if role == 'user':
                                    messages.append({'role': 'user', 'content': text})
                                elif role == 'tool':
                                    # 工具调用结果 — 可能含history_id(图片/视频)
                                    try:
                                        outer = json.loads(text)
                                        inner_str = outer.get('data', '{}')
                                        if isinstance(inner_str, str):
                                            inner = json.loads(inner_str)
                                        else:
                                            inner = inner_str
                                        hid = (inner.get('data') or {}).get('history_id', '')
                                        if hid:
                                            st = get_status(self.client, hid)
                                            images = []
                                            if st and st.get('success'):
                                                for item in (st.get('data') or {}).get('item_list', []):
                                                    for li in (item.get('image') or {}).get('large_images', []):
                                                        if li.get('image_url'):
                                                            images.append({'url': li['image_url']})
                                            msg = {'role': 'assistant', 'content': '', 'images': images}
                                            if reasoning:
                                                msg['reasoning'] = reasoning
                                            if images:
                                                messages.append(msg)
                                    except:
                                        pass
                                elif role == 'assistant':
                                    msg = {'role': 'assistant', 'content': text}
                                    if reasoning:
                                        msg['reasoning'] = reasoning
                                    messages.append(msg)
                        
                        # 处理有reasoning但没有content_parts的assistant消息（真正的思考过程）
                        for mid, m in sorted_items:
                            author = (m or {}).get('author') or {}
                            content = (m or {}).get('content') or {}
                            role = author.get('role', '')
                            if role != 'assistant':
                                continue
                            reasoning = content.get('reasoning_content', '')
                            if not reasoning:
                                continue
                            # 检查这个reasoning是否已经被包含在messages中
                            already_has = any(msg.get('reasoning') == reasoning for msg in messages)
                            if not already_has:
                                # 插入到第一个assistant消息之前
                                insert_idx = next((i for i, msg in enumerate(messages) if msg.get('role') == 'assistant'), len(messages))
                                messages.insert(insert_idx, {'role': 'assistant', 'content': '', 'reasoning': reasoning})
                        
                        ct = asset.get('create_time') or asset.get('created_time') or 0
                        try:
                            ct = float(ct) / 1000 if ct > 1e12 else float(ct)
                        except:
                            ct = 0
                        
                        return self._json({'success': True, 'conversation': {
                            'conversation_id': conv_id,
                            'title': cs.get('title', '对话'),
                            'messages': messages,
                            'updated_at': ct,
                            'source': 'jimeng',
                        }})
            except Exception:
                pass
            
            return self._json({'success': False, 'error': '对话不存在'})
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})

    def _api_agent_conv_save(self):
        """保存Agent对话"""
        try:
            body = self._read_body()
            conv_id = body.get('conversation_id', '')
            title = body.get('title', '')
            messages = body.get('messages', [])

            if not conv_id:
                import uuid
                conv_id = str(uuid.uuid4())

            if not title and messages:
                # 自动取第一条用户消息作标题
                for m in messages:
                    if m.get('role') == 'user':
                        title = m.get('content', '')[:30]
                        break

            # 保存对话详情
            conv_dir = _get_agent_conv_dir()
            conv_file = os.path.join(conv_dir, f'{conv_id}.json')
            with open(conv_file, 'w') as f:
                json.dump({
                    'conversation_id': conv_id,
                    'title': title,
                    'messages': messages,
                    'updated_at': time.time(),
                }, f, ensure_ascii=False, indent=1)

            # 更新对话列表
            convs = _load_agent_conversations()
            # 移除旧记录
            convs = [c for c in convs if c.get('conversation_id') != conv_id]
            convs.insert(0, {
                'conversation_id': conv_id,
                'title': title,
                'message_count': len(messages),
                'updated_at': time.time(),
            })
            _save_agent_conversations(convs)

            return self._json({'success': True, 'conversation_id': conv_id})
        except Exception as e:
            return self._json({'success': False, 'error': str(e)})




def format_time(ts):
    """Format unix timestamp to readable string."""
    try:
        if not ts:
            return ''
        dt = datetime.fromtimestamp(ts, tz=BJT)
        return dt.strftime('%m-%d %H:%M')
    except Exception:
        return ''


# ============================================================
# Main
# ============================================================

def main():
    parser = argparse.ArgumentParser(description='即梦 Web 控制台')
    parser.add_argument('--port', type=int, default=8899)
    parser.add_argument('--host', default='0.0.0.0')
    args = parser.parse_args()

    print(f'🎨 即梦控制台启动中...')
    print(f'   http://localhost:{args.port}')

    # Warm up cover cache from disk
    _load_cover_cache()

    # Init client
    try:
        Handler.client = JimengClient()
        sid = getattr(Handler.client, 'session_id', '')
        print(f'   session: {sid[:20]}...' if sid else '   session: (空)')
    except Exception as e:
        print(f'   ⚠️ 客户端初始化失败: {e}')
        print(f'   部分功能可能不可用')

    server = HTTPServer((args.host, args.port), Handler)
    print(f'   监听: {args.host}:{args.port}')
    print(f'   按 Ctrl+C 停止')
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')
        server.server_close()


if __name__ == '__main__':
    main()
