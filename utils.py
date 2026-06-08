"""
即梦API通用工具函数
结果URL提取、下载、格式化
"""
import os
import json
import urllib.request
import urllib.error

__all__ = [
    'extract_image_urls', 'extract_video_url', 'download_result',
    'format_error', 'auto_wait_and_download',
]


def extract_image_urls(item_list: list) -> list:
    """
    从生成结果的item_list中提取图片URL列表

    Args:
        item_list: aigc_data.item_list

    Returns:
        list of str: 图片URL列表
    """
    urls = []
    for item in item_list or []:
        # 尝试多种字段名
        for key in ('image_url', 'url', 'download_url', 'cover_url'):
            url = item.get(key, '')
            if url and url.startswith('http'):
                urls.append(url)
                break
        # 嵌套在 image 字段中
        img = item.get('image', {})
        if isinstance(img, dict):
            for key in ('url', 'download_url', 'image_url'):
                url = img.get(key, '')
                if url and url.startswith('http'):
                    urls.append(url)
                    break
    return urls


def extract_video_url(item_list: list) -> str:
    """
    从生成结果的item_list中提取视频URL

    Args:
        item_list: aigc_data.item_list

    Returns:
        str: 视频URL，未找到返回空字符串
    """
    for item in item_list or []:
        # 直接字段
        for key in ('video_url', 'url', 'download_url'):
            url = item.get(key, '')
            if url and url.startswith('http') and '.mp4' in url:
                return url
        # 嵌套在 video 字段中
        vid = item.get('video', {})
        if isinstance(vid, dict):
            for key in ('url', 'download_url', 'video_url'):
                url = vid.get(key, '')
                if url and url.startswith('http'):
                    return url
    return ''


def download_result(url: str, save_path: str, timeout: int = 120) -> dict:
    """
    下载生成结果（图片/视频）到本地

    Args:
        url: 下载URL
        save_path: 保存路径
        timeout: 超时秒数

    Returns:
        dict: {success, data: {path, size}}
    """
    try:
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        with open(save_path, 'wb') as f:
            f.write(data)
        return {
            'success': True,
            'data': {'path': save_path, 'size': len(data)},
        }
    except Exception as e:
        return {'success': False, 'error': str(e)}


def format_error(result: dict) -> str:
    """
    格式化错误信息，附带错误码说明

    Args:
        result: API返回结果

    Returns:
        str: 格式化的错误信息
    """
    ret = str(result.get('ret', ''))
    errmsg = result.get('errmsg', result.get('error', ''))

    # 错误码含义
    code_meanings = {
        '0': '成功',
        '1000': '参数错误',
        '1001': '频率限制',
        '1002': 'draft_content格式错误',
        '1003': '积分不足',
        '1015': 'Session过期，请重新登录',
        '1016': '无权限',
        '2000': '服务端错误',
    }
    meaning = code_meanings.get(ret, '')
    if meaning:
        return f"[{ret}] {meaning}: {errmsg}"
    return f"[{ret}] {errmsg}"


def auto_wait_and_download(client, generate_result: dict,
                           save_dir: str = "./output",
                           poll_interval: float = 3.0,
                           max_wait: float = 300.0) -> dict:
    """
    自动等待生成完成并下载结果

    Args:
        client: JimengClient实例
        generate_result: text_to_image/video等生成函数的返回值
        save_dir: 保存目录
        poll_interval: 轮询间隔秒数
        max_wait: 最大等待秒数

    Returns:
        dict: {success, data: {history_id, files: [{path, url}]}}
    """
    from .tasks import wait_for_completion

    if not generate_result.get('success'):
        return generate_result

    data = generate_result.get('data', {})
    history_id = data.get('history_id', '')
    if not history_id:
        return {'success': False, 'error': 'no history_id in result'}

    # 等待完成
    final = wait_for_completion(client, history_id,
                                poll_interval=poll_interval,
                                max_wait=max_wait)
    if not final.get('success'):
        return final

    final_data = final.get('data', {})
    item_list = final_data.get('item_list', data.get('item_list', []))

    # 下载图片或视频
    os.makedirs(save_dir, exist_ok=True)
    files = []

    image_urls = extract_image_urls(item_list)
    if image_urls:
        for i, url in enumerate(image_urls):
            ext = 'png'
            path = os.path.join(save_dir, f"{history_id}_{i}.{ext}")
            r = download_result(url, path)
            if r.get('success'):
                files.append({'path': r['data']['path'], 'url': url, 'type': 'image'})
    else:
        video_url = extract_video_url(item_list)
        if video_url:
            path = os.path.join(save_dir, f"{history_id}.mp4")
            r = download_result(video_url, path)
            if r.get('success'):
                files.append({'path': r['data']['path'], 'url': video_url, 'type': 'video'})

    return {
        'success': True,
        'data': {
            'history_id': history_id,
            'files': files,
            'status': final_data.get('status', ''),
        },
    }
