"""
短视频去水印解析模块
支持平台: 抖音、快手、小红书、B站、微博、即梦
基于 jiuhunwl/short_videos 逆向，纯Python实现（urllib，零外部依赖）
"""

import json
import re
import urllib.request
import urllib.parse
import urllib.error
import ssl

# 禁用SSL验证
ssl_ctx = ssl.create_default_context()
ssl_ctx.check_hostname = False
ssl_ctx.verify_mode = ssl.CERT_NONE

UA_DESKTOP = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36'
UA_MOBILE = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36'


def _request(url, headers=None, method='GET', data=None, follow_redirects=True, timeout=15):
    """统一HTTP请求"""
    if headers is None:
        headers = {}
    if 'User-Agent' not in headers:
        headers['User-Agent'] = UA_DESKTOP

    req = urllib.request.Request(url, headers=headers, method=method)
    if data:
        if isinstance(data, dict):
            data = json.dumps(data).encode('utf-8')
            req.add_header('Content-Type', 'application/json')
        elif isinstance(data, str):
            data = data.encode('utf-8')
        req.data = data

    try:
        resp = urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx)
        # 获取最终URL（处理重定向）
        final_url = resp.geturl()
        content = resp.read().decode('utf-8', errors='replace')
        return content, resp.status, final_url
    except urllib.error.HTTPError as e:
        return None, e.code, None
    except Exception as e:
        return None, 0, None


def _get_redirect_url(url, timeout=10):
    """获取重定向后的真实URL"""
    req = urllib.request.Request(url, headers={'User-Agent': UA_DESKTOP})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx)
        return resp.geturl()
    except Exception:
        return url


def _ok(msg, data):
    return {'code': 200, 'msg': msg, 'data': data}


def _err(code, msg):
    return {'code': code, 'msg': msg}


# ============================================================
# 抖音
# ============================================================

def _douyin_extract_id(url):
    """从抖音URL中提取视频ID"""
    patterns = [
        r'/video/(\d+)',
        r'modal_id=(\d+)',
        r'/note/(\d+)',
        r'/share/slides/(\d+)',
        r'/share/video/(\d+)',
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    # 纯数字
    if re.match(r'^\d{10,}$', url.strip()):
        return url.strip()
    return None


def parse_douyin(url):
    """
    解析抖音分享链接
    返回: {code, msg, data: {title, author, cover, url, type, images, duration}}
    """
    if not url:
        return _err(400, '请输入抖音链接')

    # 清理URL
    url = url.strip()

    # 如果是短链接，先获取重定向
    domain = urllib.parse.urlparse(url).hostname or ''
    if 'v.douyin.com' in domain or '抖音' in url:
        # 从文本中提取URL
        url_match = re.search(r'https?://[^\s<>"\']+', url)
        if url_match:
            url = url_match.group(0)
        url = _get_redirect_url(url)

    vid = _douyin_extract_id(url)
    if not vid:
        return _err(400, f'无法提取视频ID，链接: {url}')

    # 请求视频页面
    page_url = f'https://www.douyin.com/video/{vid}'
    headers = {
        'User-Agent': UA_DESKTOP,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Referer': 'https://www.douyin.com/',
    }
    content, status, final_url = _request(page_url, headers=headers)
    if not content:
        return _err(500, '请求抖音页面失败')

    # 提取RENDER_DATA
    data = None
    m = re.search(r'<script id="RENDER_DATA" type="application/json">(.*?)</script>', content, re.S)
    if m:
        try:
            json_str = urllib.parse.unquote(m.group(1))
            data = json.loads(json_str)
            # 导航到videoDetail
            if 'app' in data and 'videoDetail' in data['app']:
                data = data['app']['videoDetail']
        except:
            pass

    # 备用：_ROUTER_DATA
    if not data:
        m2 = re.search(r'window\._ROUTER_DATA\s*=\s*(.*?)</script>', content, re.S)
        if m2:
            try:
                router = json.loads(m2.group(1))
                if 'loaderData' in router:
                    for key, val in router['loaderData'].items():
                        if key.startswith('video_') and 'videoInfoRes' in val:
                            items = val['videoInfoRes'].get('item_list', [])
                            if items:
                                data = items[0]
                                break
            except:
                pass

    if not data:
        return _err(404, '解析失败，未找到视频数据')

    # 格式化结果
    return _format_douyin(data)


def _format_douyin(detail):
    """格式化抖音数据"""
    title = detail.get('desc', '')
    author_info = detail.get('authorInfo') or detail.get('author', {})
    author_name = author_info.get('nickname', '')
    author_id = author_info.get('uid', '')
    avatar = ''
    if 'avatarUri' in author_info:
        avatar = author_info['avatarUri']
    elif 'avatar_thumb' in author_info:
        url_list = author_info['avatar_thumb'].get('url_list', [])
        if url_list:
            avatar = url_list[0]

    # 封面
    cover = ''
    video = detail.get('video', {})
    for key in ['originCover', 'origin_cover']:
        if key in video:
            v = video[key]
            if isinstance(v, dict):
                url_list = v.get('urlList') or v.get('url_list', [])
                if url_list:
                    cover = url_list[0]
            elif isinstance(v, str):
                cover = v
    if not cover:
        cover_obj = video.get('cover', {})
        if isinstance(cover_obj, dict):
            url_list = cover_obj.get('urlList') or cover_obj.get('url_list', [])
            if url_list:
                cover = url_list[0]
        elif isinstance(cover_obj, str):
            cover = cover_obj

    # 视频URL
    video_url = ''
    play_addr = video.get('play_addr', {})
    if isinstance(play_addr, dict):
        url_list = play_addr.get('url_list', [])
        if url_list:
            video_url = url_list[0]

    # 图集
    images = []
    if 'images' in detail:
        for img in detail['images']:
            if isinstance(img, dict):
                url_list = img.get('url_list', [])
                if url_list:
                    images.append(url_list[0])

    # 时长
    duration = video.get('duration', 0)

    result = {
        'type': 'video' if video_url else ('image_set' if images else 'unknown'),
        'title': title,
        'author': {'name': author_name, 'id': author_id, 'avatar': avatar},
        'cover': cover,
        'url': video_url,
        'duration': duration,
        'images': images,
    }

    # 音乐
    music = detail.get('music', {})
    if music:
        result['music'] = {
            'title': music.get('musicName') or music.get('title', ''),
            'author': music.get('ownerNickname') or music.get('author', ''),
            'url': '',
        }
        play_url = music.get('playUrl', {}) or music.get('play_url', {})
        if isinstance(play_url, dict):
            result['music']['url'] = play_url.get('uri', '')
        elif isinstance(play_url, str):
            result['music']['url'] = play_url

    return _ok('解析成功', result)


# ============================================================
# B站
# ============================================================

def _bilibili_extract_bvid(url):
    """从B站URL中提取BV号"""
    # b23.tv 短链接
    if 'b23.tv' in url:
        url = _get_redirect_url(url)

    m = re.search(r'(BV[a-zA-Z0-9]+)', url)
    if m:
        return m.group(1)

    # /video/BVxxx
    m2 = re.search(r'/video/(BV[a-zA-Z0-9]+)', url)
    if m2:
        return m2.group(1)

    return None


def parse_bilibili(url):
    """
    解析B站视频链接
    返回: {code, msg, data: {title, cover, author, url, videos}}
    """
    if not url:
        return _err(400, '请输入B站链接')

    url = url.strip()
    # 从文本中提取URL
    url_match = re.search(r'https?://[^\s<>"\']+', url)
    if url_match:
        url = url_match.group(0)

    bvid = _bilibili_extract_bvid(url)
    if not bvid:
        return _err(400, '无法提取BV号')

    headers = {
        'User-Agent': UA_DESKTOP,
        'Referer': 'https://www.bilibili.com/',
    }

    # 获取视频信息
    view_url = f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}'
    content, status, _ = _request(view_url, headers=headers)
    if not content:
        return _err(500, '请求B站API失败')

    try:
        view_data = json.loads(content)
    except:
        return _err(500, 'JSON解析失败')

    if view_data.get('code') != 0:
        return _err(404, view_data.get('message', '视频不存在'))

    vdata = view_data['data']
    pages = vdata.get('pages', [])

    videos = []
    for page in pages:
        cid = page['cid']
        play_url = f'https://api.bilibili.com/x/player/playurl?otype=json&fnver=0&fnval=3&player=3&qn=112&bvid={bvid}&cid={cid}&platform=html5&high_quality=1'
        play_content, _, _ = _request(play_url, headers=headers)
        video_url = ''
        if play_content:
            try:
                play_data = json.loads(play_content)
                durl = play_data.get('data', {}).get('durl', [])
                if durl:
                    raw_url = durl[0].get('url', '')
                    # 替换为更快的CDN
                    parts = raw_url.split('.bilivideo.com/')
                    if len(parts) > 1:
                        video_url = 'https://upos-sz-mirrorhw.bilivideo.com/' + parts[1]
                    else:
                        video_url = raw_url
            except:
                pass

        videos.append({
            'title': page.get('part', ''),
            'duration': page.get('duration', 0),
            'url': video_url,
            'index': page.get('page', 1),
        })

    return _ok('解析成功', {
        'type': 'video',
        'title': vdata.get('title', ''),
        'cover': vdata.get('pic', ''),
        'author': {
            'name': vdata.get('owner', {}).get('name', ''),
            'avatar': vdata.get('owner', {}).get('face', ''),
        },
        'description': vdata.get('desc', ''),
        'url': videos[0]['url'] if videos else '',
        'videos': videos,
        'totalVideos': len(videos),
    })


# ============================================================
# 微博
# ============================================================

def _weibo_extract_id(url):
    """从微博URL中提取视频ID"""
    # show?fid=xxx
    m = re.search(r'fid=(\d+:\d+)', url)
    if m:
        return m.group(1)
    # 数字:数字格式
    m2 = re.search(r'(\d+:\d+)', url)
    if m2:
        return m2.group(1)
    # /tv/show/xxx
    m3 = re.search(r'/tv/show/(\S+)', url)
    if m3:
        return m3.group(1)
    return None


def parse_weibo(url):
    """
    解析微博视频链接
    返回: {code, msg, data: {title, author, cover, url}}
    """
    if not url:
        return _err(400, '请输入微博链接')

    url = url.strip()
    url_match = re.search(r'https?://[^\s<>"\']+', url)
    if url_match:
        url = url_match.group(0)

    # 短链接重定向
    domain = urllib.parse.urlparse(url).hostname or ''
    if 't.cn' in domain or 'weibo.com' not in domain:
        url = _get_redirect_url(url)

    vid = _weibo_extract_id(url)
    if not vid:
        return _err(400, '无法提取视频ID')

    headers = {
        'User-Agent': UA_DESKTOP,
        'Referer': f'https://weibo.com/tv/show/{vid}',
        'Content-Type': 'application/x-www-form-urlencoded',
    }

    api_url = f'https://weibo.com/tv/api/component?page=/tv/show/{vid}'
    post_data = f'data={{"Component_Play_Playinfo":{{"oid":"{vid}"}}}}'

    content, status, _ = _request(api_url, headers=headers, method='POST', data=post_data)
    if not content:
        return _err(500, '请求微博API失败')

    try:
        result = json.loads(content)
    except:
        return _err(500, 'JSON解析失败')

    play_info = result.get('data', {}).get('Component_Play_Playinfo', {})
    if not play_info:
        return _err(404, '解析失败，未找到视频信息')

    urls = play_info.get('urls', {})
    video_url = ''
    if urls:
        first_key = next(iter(urls))
        video_url = 'https:' + urls[first_key] if not urls[first_key].startswith('http') else urls[first_key]

    return _ok('解析成功', {
        'type': 'video',
        'title': play_info.get('title', ''),
        'author': {
            'name': play_info.get('author', ''),
            'avatar': 'https:' + play_info.get('avatar', '') if play_info.get('avatar', '').startswith('//') else play_info.get('avatar', ''),
        },
        'cover': 'https:' + play_info.get('cover_image', '') if play_info.get('cover_image', '').startswith('//') else play_info.get('cover_image', ''),
        'url': video_url,
        'time': play_info.get('real_date', ''),
    })


# ============================================================
# 小红书
# ============================================================

def _xhs_extract_id(url):
    """从小红书URL中提取笔记ID"""
    patterns = [
        r'/discovery/item/([a-zA-Z0-9]+)',
        r'/explore/([a-zA-Z0-9]+)',
        r'/item/([a-zA-Z0-9]+)',
        r'/note/([a-zA-Z0-9]+)',
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None


def parse_xiaohongshu(url):
    """
    解析小红书分享链接
    返回: {code, msg, data: {title, author, cover, url, images, type}}
    """
    if not url:
        return _err(400, '请输入小红书链接')

    url = url.strip()
    url_match = re.search(r'https?://[^\s<>"\']+', url)
    if url_match:
        url = url_match.group(0)

    # 替换域名
    url = url.replace('xhs.com', 'xhslink.com')

    # 短链接重定向
    domain = urllib.parse.urlparse(url).hostname or ''
    if 'xhslink.com' in domain or 'xiaohongshu.com' not in domain:
        url = _get_redirect_url(url)

    note_id = _xhs_extract_id(url)
    if not note_id:
        return _err(400, f'无法提取笔记ID，链接: {url}')

    headers = {
        'User-Agent': UA_DESKTOP,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
    }

    # 请求页面
    page_url = f'https://www.xiaohongshu.com/explore/{note_id}'
    content, status, _ = _request(page_url, headers=headers)
    if not content:
        return _err(500, '请求小红书页面失败')

    # 提取 __INITIAL_STATE__
    data = None
    m = re.search(r'window\.__INITIAL_STATE__\s*=\s*({[\s\S]*?})</script>', content, re.S)
    if m:
        try:
            # 处理undefined
            json_str = m.group(1).replace('undefined', 'null')
            state = json.loads(json_str)
            note_data = state.get('note', {}).get('noteDetailMap', {})
            if note_data:
                # 取第一个笔记
                first_key = next(iter(note_data))
                note = note_data[first_key].get('note', {})
                data = note
        except Exception as e:
            pass

    if not data:
        return _err(404, '解析失败，未找到笔记数据')

    # 格式化
    title = data.get('title', '')
    desc = data.get('desc', '')
    author = data.get('user', {})
    note_type = data.get('type', 'normal')  # normal=图文, video=视频

    # 图片列表
    images = []
    image_list = data.get('imageList', [])
    for img in image_list:
        info_list = img.get('infoList', [])
        if info_list:
            # 取最大的图
            images.append(info_list[-1].get('url', ''))
        elif 'urlDefault' in img:
            images.append(img['urlDefault'])

    # 视频
    video_url = ''
    video_info = data.get('video', {})
    if video_info:
        media = video_info.get('media', {})
        stream = media.get('stream', {})
        h264 = stream.get('h264', [])
        if h264:
            video_url = h264[-1].get('masterUrl', '')

    # 封面
    cover = ''
    if image_list:
        info_list = image_list[0].get('infoList', [])
        if info_list:
            cover = info_list[-1].get('url', '')

    return _ok('解析成功', {
        'type': 'video' if note_type == 'video' else 'image_set',
        'title': title,
        'description': desc,
        'author': {
            'name': author.get('nickname', ''),
            'id': author.get('userId', ''),
            'avatar': author.get('avatar', ''),
        },
        'cover': cover,
        'url': video_url,
        'images': images,
    })


# ============================================================
# 快手
# ============================================================

def _ks_extract_id(url):
    """从快手URL中提取视频ID"""
    patterns = [
        r'/short-video/(\w+)',
        r'/photo/(\w+)',
        r'productId=(\w+)',
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None


def parse_kuaishou(url):
    """
    解析快手分享链接
    返回: {code, msg, data: {title, author, cover, url}}
    """
    if not url:
        return _err(400, '请输入快手链接')

    url = url.strip()
    url_match = re.search(r'https?://[^\s<>"\']+', url)
    if url_match:
        url = url_match.group(0)

    # 短链接重定向
    domain = urllib.parse.urlparse(url).hostname or ''
    if 'v.kuaishou.com' in domain or 'short-video' not in url:
        url = _get_redirect_url(url)

    vid = _ks_extract_id(url)
    if not vid:
        return _err(400, f'无法提取视频ID，链接: {url}')

    headers = {
        'User-Agent': UA_DESKTOP,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Referer': 'https://www.kuaishou.com/',
    }

    page_url = f'https://www.kuaishou.com/short-video/{vid}'
    content, status, _ = _request(page_url, headers=headers)
    if not content:
        return _err(500, '请求快手页面失败')

    # 提取 __APOLLO_STATE__
    data = None
    m = re.search(r'window\.__APOLLO_STATE__\s*=\s*({[\s\S]*?});?\s*</script>', content, re.S)
    if m:
        try:
            state = json.loads(m.group(1))
            # 查找视频数据
            for key, val in state.items():
                if 'Photo' in key and isinstance(val, dict) and 'photoUrl' in val:
                    data = val
                    break
        except:
            pass

    # 备用：_ROUTER_DATA
    if not data:
        m2 = re.search(r'window\._ROUTER_DATA\s*=\s*({[\s\S]*?})</script>', content, re.S)
        if m2:
            try:
                router = json.loads(m2.group(1))
                # 深度查找
                def find_photo(obj):
                    if isinstance(obj, dict):
                        if 'photoUrl' in obj:
                            return obj
                        for v in obj.values():
                            r = find_photo(v)
                            if r:
                                return r
                    elif isinstance(obj, list):
                        for v in obj:
                            r = find_photo(v)
                            if r:
                                return r
                    return None

                data = find_photo(router)
            except:
                pass

    if not data:
        return _err(404, '解析失败，未找到视频数据')

    video_url = data.get('photoUrl', '')
    cover = data.get('coverUrl', '') or data.get('webpCoverUrl', '')
    title = data.get('caption', '')
    author_name = data.get('userName', '')
    author_id = data.get('userId', '')

    return _ok('解析成功', {
        'type': 'video',
        'title': title,
        'author': {'name': author_name, 'id': author_id},
        'cover': cover,
        'url': video_url,
        'duration': data.get('duration', 0),
    })


# ============================================================
# 即梦
# ============================================================

def parse_jimeng(url):
    """
    解析即梦分享链接（公开作品，不需要session）
    使用 /mweb/v1/get_item_info 接口
    """
    if not url:
        return _err(400, '请输入即梦链接')

    url = url.strip()
    url_match = re.search(r'https?://[^\s<>"\']+', url)
    if url_match:
        url = url_match.group(0)

    # 提取item_id
    item_id = None
    m = re.search(r'/s/(\w+)', url)
    if m:
        # 短链接，需要重定向
        url = _get_redirect_url(url)

    # 从URL中提取ID
    m2 = re.search(r'(\d{16,})', url)
    if m2:
        item_id = m2.group(1)

    if not item_id:
        return _err(400, f'无法提取作品ID，链接: {url}')

    headers = {
        'User-Agent': UA_DESKTOP,
        'Content-Type': 'application/json',
    }

    api_url = 'https://jimeng.jianying.com/mweb/v1/get_item_info'
    post_data = {'published_item_id': item_id}

    content, status, _ = _request(api_url, headers=headers, method='POST', data=post_data)
    if not content:
        return _err(500, '请求即梦API失败')

    try:
        result = json.loads(content)
    except:
        return _err(500, 'JSON解析失败')

    if result.get('ret') != '0' and result.get('ret') != 0:
        return _err(404, result.get('errmsg', '解析失败'))

    detail = result.get('data', {})
    common = detail.get('common_attr', {})
    author = detail.get('author', {})
    video = detail.get('video', {})

    # 封面
    cover_url = ''
    cover_map = common.get('cover_url_map', {})
    if cover_map:
        for q in ['1080', '720', 'original']:
            if q in cover_map:
                cover_url = cover_map[q]
                break
        if not cover_url:
            cover_url = next(iter(cover_map.values()), '')

    # 视频URL
    video_url = ''
    transcoded = video.get('transcoded_video', {})
    origin_video = video.get('origin_video', {})
    if transcoded and 'origin' in transcoded:
        video_url = transcoded['origin'].get('video_url', '')
    if not video_url and origin_video:
        video_url = origin_video.get('video_url', '')

    return _ok('解析成功', {
        'type': 'video' if video_url else 'image',
        'title': common.get('description', ''),
        'author': {
            'name': author.get('name', ''),
            'id': author.get('uid', ''),
            'avatar': author.get('avatar_url', ''),
        },
        'cover': cover_url,
        'url': video_url,
    })


# ============================================================
# 统一入口
# ============================================================

PLATFORM_PARSERS = {
    'douyin': {
        'name': '抖音',
        'domains': ['douyin.com', 'v.douyin.com', 'iesdouyin.com'],
        'parser': parse_douyin,
    },
    'bilibili': {
        'name': 'B站',
        'domains': ['bilibili.com', 'b23.tv'],
        'parser': parse_bilibili,
    },
    'weibo': {
        'name': '微博',
        'domains': ['weibo.com', 'weibo.cn', 't.cn'],
        'parser': parse_weibo,
    },
    'xiaohongshu': {
        'name': '小红书',
        'domains': ['xiaohongshu.com', 'xhslink.com', 'xhs.com'],
        'parser': parse_xiaohongshu,
    },
    'kuaishou': {
        'name': '快手',
        'domains': ['kuaishou.com', 'v.kuaishou.com', 'gifshow.com'],
        'parser': parse_kuaishou,
    },
    'jimeng': {
        'name': '即梦',
        'domains': ['jimeng.jianying.com'],
        'parser': parse_jimeng,
    },
}


def detect_platform(url):
    """自动检测平台"""
    if not url:
        return None
    url_lower = url.lower()
    for key, info in PLATFORM_PARSERS.items():
        for domain in info['domains']:
            if domain in url_lower:
                return key
    return None


def parse_video(url, platform=None):
    """
    统一解析入口
    Args:
        url: 视频分享链接
        platform: 平台名称（可选，自动检测）
    Returns:
        {code, msg, data: {...}}
    """
    if not platform:
        platform = detect_platform(url)

    if not platform or platform not in PLATFORM_PARSERS:
        return _err(400, f'不支持的平台，支持: {", ".join(PLATFORM_PARSERS.keys())}')

    parser = PLATFORM_PARSERS[platform]['parser']
    try:
        return parser(url)
    except Exception as e:
        return _err(500, f'解析异常: {str(e)}')
