#!/usr/bin/env python3
"""灵感API - 通过即梦真实API获取灵感数据"""

import json


def get_explore_feed(client, category_id=11222, offset=0):
    """获取灵感页面的瀑布流数据
    
    Args:
        client: JimengClient实例
        category_id: 分类ID (11222=默认)
        offset: 偏移量
    
    Returns:
        (items_list, meta_dict)
        items_list: list of items with id, cover_url, prompt, author, type, aspect_ratio
        meta_dict: {has_more, next_offset}
    """
    body = {
        'category_id': category_id,
        'offset': offset,
        'feed_refer': 'feed_enterauto',
        'filter': {
            'work_type_list': ['video', 'image', 'canvas']
        },
        'image_info': {
            'width': 2048,
            'height': 2048,
            'format': 'webp'
        }
    }
    
    result = client.signed_post('/mweb/v1/get_explore', body)
    
    if result.get('ret') != '0':
        return [], {'error': result.get('errmsg', 'unknown error')}
    
    data = result.get('data', {})
    items = data.get('item_list', [])
    has_more = data.get('has_more', False)
    next_offset = data.get('next_offset', 0)
    
    parsed = []
    for item in items:
        ca = item.get('common_attr', {})
        author = item.get('author', {})
        aigc_params = item.get('aigc_image_params', {})
        
        # 获取提示词
        prompt = aigc_params.get('reference_prompt', '')
        
        # 获取封面URL
        cover_url = ca.get('cover_url', '')
        cover_map = ca.get('cover_url_map', {})
        
        # 获取图片URL列表
        image_urls = []
        item_urls = ca.get('item_urls', [])
        if item_urls:
            image_urls = [u for u in item_urls if u]
        if not image_urls and cover_url:
            image_urls = [cover_url]
        
        # 判断类型
        effect_type = ca.get('effect_type', 0)
        if effect_type == 9:
            content_type = 'image'
        elif effect_type in (10, 11):
            content_type = 'video'
        else:
            content_type = 'image'
        
        # 获取宽高比
        aspect_ratio = ca.get('aspect_ratio', 1.0)
        
        # 获取作者信息
        author_name = author.get('name', '') or author.get('nickname', '') or author.get('username', '')
        author_avatar = author.get('avatar_url', '')
        
        # 获取点赞数
        statistic = item.get('statistic', {})
        likes = statistic.get('favorite_num', 0)
        
        parsed.append({
            'id': ca.get('id', ''),
            'type': content_type,
            'prompt': prompt,
            'cover_url': cover_url,
            'cover_map': cover_map,
            'image_urls': image_urls,
            'aspect_ratio': aspect_ratio,
            'author': {
                'name': author_name,
                'avatar': author_avatar,
            },
            'likes': likes,
            'create_time': ca.get('create_time', 0),
        })
    
    return parsed, {'has_more': has_more, 'next_offset': next_offset}


if __name__ == '__main__':
    import sys
    sys.path.insert(0, '/opt/data/scripts')
    from jimeng_client import JimengClient
    
    client = JimengClient()
    items, meta = get_explore_feed(client)
    
    print(f'Got {len(items)} items, meta: {meta}')
    for i, item in enumerate(items[:5]):
        print(f'\n--- Item {i} ---')
        print(f'  ID: {item["id"]}')
        print(f'  Type: {item["type"]}')
        prompt = item['prompt']
        print(f'  Prompt: {prompt[:100]}...' if len(prompt) > 100 else f'  Prompt: {prompt}')
        print(f'  Cover: {item["cover_url"][:80]}...')
        print(f'  Author: {item["author"]["name"]}')
        print(f'  Ratio: {item["aspect_ratio"]}')
