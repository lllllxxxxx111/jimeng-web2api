"""
积分查询 - 查询积分余额和积分消耗历史
"""
import json
from datetime import datetime, timezone, timedelta

__all__ = ['get_credit', 'get_credit_history']

# history_type: 1=收入(赠送/返还), 2=消耗(生成/清零)


def get_credit(client):
    """查询当前积分余额"""
    r = client.signed_post('/commerce/v1/benefits/user_credit', {})
    if r.get('ret') != '0':
        return {'success': False, 'error': r.get('errmsg', '查询失败')}
    data = r.get('data', {})
    credit = data.get('credit', {})
    expiring = data.get('expiring_credits', [])
    detail = data.get('credits_detail', {})
    return {
        'success': True,
        'credit': {
            'gift': credit.get('gift_credit', 0),
            'purchase': credit.get('purchase_credit', 0),
            'vip': credit.get('vip_credit', 0),
            'total': sum(credit.values()),
        },
        'expiring': expiring,
        'detail': detail,
    }


def get_credit_history(client, history_type=None, count=20, cursor='0'):
    """
    查询积分消耗历史

    Args:
        client: JimengClient实例
        history_type: 1=收入(赠送/返还), 2=消耗(生成/清零), None=全部
        count: 每页数量(默认20)
        cursor: 分页游标(默认'0'从头开始)

    Returns:
        {
            'success': True/False,
            'records': [
                {
                    'amount': 12,
                    'create_time': 1780269521,
                    'title': '图片生成',
                    'history_type': 2,  # 1=收入, 2=消耗
                    'submit_id': '...',
                    'trade_source': '',  # FREEMIUM_RECEIVE=每日赠送, REFUND=退款
                    'status': 'Checked',
                    'history_id': '...',
                }
            ],
            'has_more': True/False,
            'cursor': '...',  # 下一页游标
        }
    """
    params = {'count': count, 'cursor': cursor}
    if history_type is not None:
        params['history_type'] = history_type

    r = client.signed_post('/commerce/v1/benefits/user_credit_history', params)
    if r.get('ret') != '0':
        return {'success': False, 'error': r.get('errmsg', '查询失败')}

    resp = r.get('response', '{}')
    if isinstance(resp, str):
        try:
            resp = json.loads(resp)
        except Exception:
            return {'success': False, 'error': '解析响应失败'}

    records = resp.get('records', [])
    # Enrich with Beijing time
    tz_bj = timezone(timedelta(hours=8))
    for rec in records:
        ct = rec.get('create_time', 0)
        if ct:
            rec['time_str'] = datetime.fromtimestamp(ct, tz=tz_bj).strftime('%m-%d %H:%M')
            rec['date_str'] = datetime.fromtimestamp(ct, tz=tz_bj).strftime('%Y-%m-%d')
        else:
            rec['time_str'] = ''
            rec['date_str'] = ''

    return {
        'success': True,
        'records': records,
        'has_more': resp.get('has_more', False),
        'cursor': resp.get('new_cursor', ''),
    }
