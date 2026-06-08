#!/usr/bin/env python3
"""
即梦文件上传模块
使用 urllib（无第三方依赖）
支持图片和视频上传
"""

__all__ = [
    'upload_image', 'upload_audio', 'upload_image_from_url', 'upload_image_from_buffer',
    'upload_video', 'upload_video_from_url', 'upload_video_from_buffer',
]

import hashlib
import hmac
import json
import time
import uuid
import zlib
import urllib.request
import urllib.parse
import urllib.error

from .client import _make_result
from .config import BASE_URL
from .session import load_session
from .fingerprint import generate_fingerprint
from .sign import build_security_headers


def _get_upload_token(client, scene=2):
    """
    获取上传令牌
    scene: 1=视频上传, 2=图片上传
    """
    body = {"scene": scene}
    extra_params = {"os": "linux", "web_version": "7.5.0", "aigc_features": "app_lip_sync"}
    r = client.signed_post("/mweb/v1/get_upload_token", body, extra_params=extra_params)
    
    if r.get("ret") == "0":
        return r.get("data", {})
    return None


def _calculate_crc32(data: bytes) -> int:
    """计算CRC32校验和"""
    return zlib.crc32(data) & 0xFFFFFFFF


def _create_aws_signature(method, url, headers, access_key_id, secret_access_key, 
                          session_token, region, service):
    """创建AWS签名v4"""
    from urllib.parse import urlparse, parse_qs, urlencode
    
    algorithm = 'AWS4-HMAC-SHA256'
    parsed = urlparse(url)
    path = parsed.path or '/'
    
    # AWS要求query参数按字母排序
    params = parse_qs(parsed.query, keep_blank_values=True)
    sorted_params = sorted(params.items())
    query = urlencode(sorted_params, doseq=True)
    
    datestamp = headers.get('x-amz-date', time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))[:8]
    amz_date = headers.get('x-amz-date', time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    
    signed_headers_list = sorted(headers.keys())
    signed_headers = ';'.join(signed_headers_list)
    
    canonical_headers = ''
    for key in signed_headers_list:
        canonical_headers += f'{key}:{headers[key]}\n'
    
    payload_hash = hashlib.sha256(b'').hexdigest()
    
    canonical_request = f'{method}\n{path}\n{query}\n{canonical_headers}\n{signed_headers}\n{payload_hash}'
    
    credential_scope = f'{datestamp}/{region}/{service}/aws4_request'
    string_to_sign = f'{algorithm}\n{amz_date}\n{credential_scope}\n{hashlib.sha256(canonical_request.encode()).hexdigest()}'
    
    def hmac_sha256(key, msg):
        import hmac
        return hmac.new(key, msg.encode() if isinstance(msg, str) else msg, hashlib.sha256).digest()
    
    k_date = hmac_sha256(('AWS4' + secret_access_key).encode(), datestamp)
    k_region = hmac_sha256(k_date, region)
    k_service = hmac_sha256(k_region, service)
    k_signing = hmac_sha256(k_service, 'aws4_request')
    
    signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
    
    return f'{algorithm} Credential={access_key_id}/{credential_scope}, SignedHeaders={signed_headers}, Signature={signature}'


def _urllib_request(method, url, headers=None, data=None, timeout=30):
    """urllib封装，返回JSON"""
    if headers is None:
        headers = {}
    
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return json.loads(body.decode('utf-8'))
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        try:
            return json.loads(body)
        except:
            return {"error": f"HTTP {e.code}: {body[:200]}"}
    except Exception as e:
        return {"error": str(e)}


# ======================== 视频上传 ========================

def upload_video_from_buffer(client, video_data: bytes, filename: str = "video.mp4") -> dict:
    """
    上传视频Buffer到VOD，获取vid
    
    Args:
        client: JimengClient实例
        video_data: 视频二进制数据
        filename: 文件名
    
    Returns:
        dict: {success, data: {vid, uri, file_size}}
    """
    # 获取上传令牌
    token_data = _get_upload_token(client, scene=1)
    if not token_data:
        return _make_result(False, error="获取上传令牌失败")
    
    access_key_id = token_data.get("access_key_id")
    secret_access_key = token_data.get("secret_access_key")
    session_token = token_data.get("session_token")
    space_name = token_data.get("space_name", "dreamina")
    
    if not all([access_key_id, secret_access_key, session_token]):
        return _make_result(False, error="上传令牌参数不完整")
    
    file_size = len(video_data)
    
    # Step 1: 申请上传权限 (ApplyUploadInner)
    timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    random_str = uuid.uuid4().hex[:10]
    
    apply_url = (
        f"https://vod.bytedanceapi.com/"
        f"?Action=ApplyUploadInner&Version=2020-11-19"
        f"&SpaceName={space_name}&FileType=video&IsInner=1"
        f"&FileSize={file_size}&s={random_str}"
    )
    
    headers_to_sign = {
        'x-amz-date': timestamp,
        'x-amz-security-token': session_token,
    }
    
    authorization = _create_aws_signature(
        method='GET', url=apply_url, headers=headers_to_sign,
        access_key_id=access_key_id, secret_access_key=secret_access_key,
        session_token=session_token, region='cn-north-1', service='vod',
    )
    
    apply_headers = {
        'accept': '*/*',
        'authorization': authorization,
        'origin': 'https://jimeng.jianying.com',
        'referer': 'https://jimeng.jianying.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36',
        'x-amz-date': timestamp,
        'x-amz-security-token': session_token,
    }
    
    apply_result = _urllib_request('GET', apply_url, headers=apply_headers, timeout=30)
    
    if apply_result.get("error"):
        return _make_result(False, error=f"申请上传权限失败: {apply_result['error']}")
    
    if apply_result.get("ResponseMetadata", {}).get("Error"):
        return _make_result(False, error=f"申请上传权限失败: {json.dumps(apply_result['ResponseMetadata']['Error'])}")
    
    # Step 2: 解析上传节点
    upload_nodes = apply_result.get("Result", {}).get("InnerUploadAddress", {}).get("UploadNodes", [])
    if not upload_nodes:
        return _make_result(False, error=f"获取上传节点失败: {json.dumps(apply_result)[:300]}")
    
    upload_node = upload_nodes[0]
    store_infos = upload_node.get("StoreInfos", [])
    if not store_infos:
        return _make_result(False, error="获取存储信息失败")
    
    store_info = store_infos[0]
    upload_host = upload_node.get("UploadHost")
    store_uri = store_info.get("StoreUri")
    auth = store_info.get("Auth")
    session_key = upload_node.get("SessionKey")
    vid = upload_node.get("Vid")
    
    if not all([upload_host, store_uri, auth, session_key, vid]):
        return _make_result(False, error="上传节点参数不完整")
    
    # Step 3: 上传视频数据
    upload_url = f"https://{upload_host}/upload/v1/{store_uri}"
    
    upload_headers = {
        'authorization': auth,
        'content-type': 'application/octet-stream',
        'origin': 'https://jimeng.jianying.com',
        'referer': 'https://jimeng.jianying.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    }
    
    upload_result = _urllib_request('PUT', upload_url, headers=upload_headers, 
                                    data=video_data, timeout=120)
    
    if upload_result.get("error"):
        return _make_result(False, error=f"上传视频失败: {upload_result['error']}")
    
    # Step 4: 确认上传
    commit_url = f"https://{upload_host}/upload/v1/{store_uri}/commit"
    commit_headers = {
        'authorization': auth,
        'content-type': 'application/json',
        'origin': 'https://jimeng.jianying.com',
        'referer': 'https://jimeng.jianying.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    }
    
    try:
        _urllib_request('POST', commit_url, headers=commit_headers, 
                        data=json.dumps({}).encode(), timeout=30)
    except Exception:
        pass  # 忽略确认失败
    
    return _make_result(True, data={
        "vid": vid,
        "uri": store_uri,
        "file_size": file_size,
        "upload_host": upload_host,
        "session_key": session_key,
    })


def upload_video_from_url(client, url: str) -> dict:
    """从URL上传视频"""
    try:
        req = urllib.request.Request(url, headers={
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        with urllib.request.urlopen(req, timeout=60) as resp:
            video_data = resp.read()
        return upload_video_from_buffer(client, video_data, "video.mp4")
    except Exception as e:
        return _make_result(False, error=f"下载视频失败: {str(e)}")


def upload_video(client, filepath: str) -> dict:
    """
    上传本地视频文件
    
    Args:
        client: JimengClient实例
        filepath: 本地视频文件路径
    
    Returns:
        dict: {success, data: {vid, uri, file_size}}
    """
    try:
        with open(filepath, "rb") as f:
            video_data = f.read()
        filename = filepath.split("/")[-1]
        return upload_video_from_buffer(client, video_data, filename)
    except Exception as e:
        return _make_result(False, error=str(e))


# ======================== 图片上传 ========================

def upload_image_from_buffer(client, data: bytes, filename: str = "image.jpg") -> dict:
    """
    从内存Buffer上传图片
    
    Args:
        client: JimengClient实例
        data: 图片二进制数据 (bytes)
        filename: 文件名
    
    Returns:
        dict: {success, data: {image_uri, uri, file_size}}
    """
    token_data = _get_upload_token(client, scene=2)
    if not token_data:
        return _make_result(False, error="获取上传令牌失败")
    
    access_key_id = token_data.get("access_key_id")
    secret_access_key = token_data.get("secret_access_key")
    session_token = token_data.get("session_token")
    space_name = token_data.get("space_name", "dreamina")
    
    if not all([access_key_id, secret_access_key, session_token]):
        return _make_result(False, error="上传令牌参数不完整")
    
    # 申请上传权限
    timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    random_str = uuid.uuid4().hex[:10]
    
    apply_url = (
        f"https://vod.bytedanceapi.com/"
        f"?Action=ApplyUploadInner&Version=2020-11-19"
        f"&SpaceName={space_name}&FileType=image&IsInner=1"
        f"&FileSize={len(data)}&s={random_str}"
    )
    
    headers_to_sign = {
        'x-amz-date': timestamp,
        'x-amz-security-token': session_token,
    }
    
    authorization = _create_aws_signature(
        method='GET', url=apply_url, headers=headers_to_sign,
        access_key_id=access_key_id, secret_access_key=secret_access_key,
        session_token=session_token, region='cn-north-1', service='vod',
    )
    
    apply_headers = {
        'accept': '*/*',
        'authorization': authorization,
        'origin': 'https://jimeng.jianying.com',
        'referer': 'https://jimeng.jianying.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36',
        'x-amz-date': timestamp,
        'x-amz-security-token': session_token,
    }
    
    apply_result = _urllib_request('GET', apply_url, headers=apply_headers, timeout=30)
    
    if apply_result.get("error"):
        return _make_result(False, error=f"申请上传权限失败: {apply_result['error']}")
    
    upload_nodes = apply_result.get("Result", {}).get("InnerUploadAddress", {}).get("UploadNodes", [])
    if not upload_nodes:
        return _make_result(False, error=f"获取上传节点失败")
    
    upload_node = upload_nodes[0]
    store_infos = upload_node.get("StoreInfos", [])
    if not store_infos:
        return _make_result(False, error="获取存储信息失败")
    
    store_info = store_infos[0]
    upload_host = upload_node.get("UploadHost")
    store_uri = store_info.get("StoreUri")
    auth = store_info.get("Auth")
    
    # 上传图片
    upload_url = f"https://{upload_host}/upload/v1/{store_uri}"
    
    upload_headers = {
        'authorization': auth,
        'content-type': 'application/octet-stream',
        'origin': 'https://jimeng.jianying.com',
        'referer': 'https://jimeng.jianying.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    }
    
    upload_result = _urllib_request('PUT', upload_url, headers=upload_headers, 
                                    data=data, timeout=60)
    
    if upload_result.get("error"):
        return _make_result(False, error=f"上传图片失败: {upload_result['error']}")
    
    return _make_result(True, data={
        "image_uri": store_uri,
        "uri": store_uri,
        "file_size": len(data),
    })


def upload_image_from_url(client, url: str) -> dict:
    """从URL上传图片"""
    try:
        req = urllib.request.Request(url, headers={
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            image_data = resp.read()
        return upload_image_from_buffer(client, image_data, "image.jpg")
    except Exception as e:
        return _make_result(False, error=f"下载图片失败: {str(e)}")


def upload_image(filepath):
    """
    上传本地图片（简单版，直接用TOS接口）
    """
    try:
        with open(filepath, "rb") as f:
            image_data = f.read()
        
        session = load_session()
        config = session["config"]
        headers = {
            'accept': 'application/json, text/plain, */*',
            'accept-language': 'zh-CN,zh;q=0.9',
            'content-type': 'application/json',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        }
        headers.update(build_security_headers(config))
        
        # 获取token
        req = urllib.request.Request(
            f"{BASE_URL}/mweb/v1/get_upload_token",
            data=json.dumps({"scene": 2}).encode(),
            headers=headers,
            method='POST',
        )
        
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        
        if data.get("ret") != "0":
            return _make_result(False, error=data.get("errmsg", "获取上传token失败"))
        
        space_name = data.get("space_name", "dreamina")
        session_token = data.get("session_token")
        
        # 上传到TOS
        upload_url = f"https://tos-hl-x.snssdk.com/v1/{space_name}/{uuid.uuid4().hex}"
        req = urllib.request.Request(
            upload_url,
            data=image_data,
            headers={
                "Authorization": f"Bearer {session_token}",
                "Content-Type": "application/octet-stream",
            },
            method='PUT',
        )
        
        with urllib.request.urlopen(req, timeout=60) as resp:
            pass
        
        return _make_result(True, data={
            "image_uri": upload_url,
            "uri": upload_url,
            "file_size": len(image_data),
        })
    except Exception as e:
        return _make_result(False, error=str(e))


def upload_audio(filepath):
    """上传音频文件"""
    try:
        with open(filepath, "rb") as f:
            audio_data = f.read()
        
        session = load_session()
        config = session["config"]
        headers = {
            'accept': 'application/json, text/plain, */*',
            'content-type': 'application/json',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        }
        headers.update(build_security_headers(config))
        
        req = urllib.request.Request(
            f"{BASE_URL}/mweb/v1/get_upload_token",
            data=json.dumps({"scene": 1}).encode(),
            headers=headers,
            method='POST',
        )
        
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        
        if data.get("ret") != "0":
            return _make_result(False, error=data.get("errmsg", "获取上传token失败"))
        
        space_name = data.get("space_name", "dreamina")
        session_token = data.get("session_token")
        
        upload_url = f"https://tos-hl-x.snssdk.com/v1/{space_name}/{uuid.uuid4().hex}"
        req = urllib.request.Request(
            upload_url,
            data=audio_data,
            headers={
                "Authorization": f"Bearer {session_token}",
                "Content-Type": "application/octet-stream",
            },
            method='PUT',
        )
        
        with urllib.request.urlopen(req, timeout=60) as resp:
            pass
        
        return _make_result(True, data={
            "audio_uri": upload_url,
            "uri": upload_url,
            "file_size": len(audio_data),
        })
    except Exception as e:
        return _make_result(False, error=str(e))
