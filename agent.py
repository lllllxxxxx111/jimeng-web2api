"""
即梦 Agent 模式对话 API
通过自然语言对话生成图片/视频，支持SSE流式输出
SSE使用JSON Patch (RFC 6902) 格式
"""
import json
import uuid
import time

__all__ = ['agent_conversation', 'agent_chat', 'agent_chat_stream']

AGENT_SKILLS = {
    "影视故事短片": "web_agent_skill_story",
    "电商套图": "web_agent_skill_ecommerce",
    "海报设计": "web_agent_skill_poster",
    "Logo设计": "web_agent_skill_brand",
}

EXTENDED_SKILLS = {
    "bgm-search": "BGM搜索",
    "ecom-idea": "电商创意",
    "ecom-ref-gen": "电商参考生成",
    "ecom-script": "电商脚本",
    "image-ecommerce": "电商素材设计",
    "image-logo": "Logo设计",
    "image-main": "创意设计",
    "image-poster": "海报设计",
}

EXTRA_PARAMS = {
    "os": "linux",
    "aid": "513695",
    "device_platform": "web",
    "region": "cn",
    "da_version": "3.1.3",
    "web_version": "7.5.0",
    "web_component_open_flag": "1",
    "commerce_with_input_video": "1",
}


def _build_body(prompt: str, conversation_id: str = None,
                skill: str = None, parent_message_id: str = ""):
    if conversation_id is None:
        conversation_id = str(uuid.uuid4())
    user_msg_id = str(uuid.uuid4())
    ts = str(int(time.time() * 1000))

    system_hints = ["dreamina_creative_consultant"]
    if skill and skill in AGENT_SKILLS:
        system_hints = [AGENT_SKILLS[skill]]

    metrics_extra = json.dumps({
        "userMessageId": user_msg_id,
        "prompt": prompt,
        "isAddImage": 0,
        "conversationId": conversation_id,
        "hasRejectedAudit": 0,
        "enterFrom": "new_conversation" if not parent_message_id else "history",
        "referenceCnt": 0,
        "position": "page_bottom_box",
    }, ensure_ascii=False)

    body = {
        "conversation_id": conversation_id,
        "messages": [{
            "author": {"role": "user"},
            "metadata": {
                "is_visually_hidden_from_conversation": False,
                "conversation_id": conversation_id,
                "parent_message_id": parent_message_id,
                "metrics_extra": metrics_extra,
                "system_hints": system_hints,
            },
            "id": user_msg_id,
            "content": {
                "content_type": "",
                "content_parts": [{"text": prompt, "is_referenced": False}],
            },
            "create_time": ts,
            "tools": [{
                "id": "consumption_reminder",
                "type": "client_function",
                "name": "points_consumption_reminder",
                "description": "积分消耗提醒",
                "parameters": '{"type":"object","properties":{},"additionalProperties":false}',
            }],
        }],
        "version": "3.0.0",
        "workspace_id": 0,
    }
    return body, conversation_id


def agent_conversation(client, prompt, conversation_id=None, skill=None, parent_message_id=""):
    """Agent对话（非流式）"""
    body, conv_id = _build_body(prompt, conversation_id, skill, parent_message_id)
    r = client.signed_post("/mweb/v1/creation_agent/v2/conversation", body, extra_params=EXTRA_PARAMS)
    if r.get("ret") == "0" or r.get("status") == "success":
        data = r.get("data", r)
        return {"success": True, "data": {"conversation_id": conv_id, "raw": data}}
    return {"success": False, "error": r.get("errmsg", str(r))}


def agent_chat(client, prompt, skill=None):
    return agent_conversation(client, prompt, skill=skill)


def agent_chat_stream(client, prompt: str, conversation_id: str = None, skill: str = None):
    """
    Agent对话SSE流式版本。
    yield dict: conversation_id / reasoning / tool_call / tool_result / text / image / summary / done / error
    """
    body, conv_id = _build_body(prompt, conversation_id, skill)
    yield {"type": "conversation_id", "conversation_id": conv_id}

    try:
        resp = client.signed_post_stream(
            "/mweb/v1/creation_agent/v2/conversation", body, extra_params=EXTRA_PARAMS,
        )
    except Exception as e:
        yield {"type": "error", "error": str(e)}
        return

    # JSON Patch状态追踪
    reasoning_buf = ""
    text_buf = ""
    tool_args_buf = ""
    tool_name = ""
    current_role = ""
    history_ids = []
    image_count = 0

    buffer = ""
    try:
        while True:
            chunk = resp.read(8192)
            if not chunk:
                break
            buffer += chunk.decode("utf-8", errors="replace")

            while "\n\n" in buffer:
                event_str, buffer = buffer.split("\n\n", 1)
                for item in _process_event(event_str, reasoning_buf, text_buf,
                                            tool_args_buf, tool_name, current_role,
                                            history_ids, image_count):
                    t = item.get("type")
                    if t == "_update_state":
                        reasoning_buf = item.get("reasoning_buf", reasoning_buf)
                        text_buf = item.get("text_buf", text_buf)
                        tool_args_buf = item.get("tool_args_buf", tool_args_buf)
                        tool_name = item.get("tool_name", tool_name)
                        current_role = item.get("current_role", current_role)
                        if item.get("history_id"):
                            history_ids.append(item["history_id"])
                        if item.get("new_image_count"):
                            image_count = item["new_image_count"]
                    else:
                        yield item
    except Exception as e:
        yield {"type": "error", "error": str(e)}

    # 处理剩余buffer
    if buffer.strip():
        for item in _process_event(buffer.strip(), reasoning_buf, text_buf,
                                    tool_args_buf, tool_name, current_role,
                                    history_ids, image_count):
            if item.get("type") != "_update_state":
                yield item

    # 返回收集到的history_ids
    if history_ids:
        yield {"type": "history_ids", "history_ids": history_ids}

    yield {"type": "done"}


def _process_event(event_str, reasoning_buf, text_buf, tool_args_buf,
                   tool_name, current_role, history_ids, image_count) -> list:
    results = []
    event_type = None
    data_lines = []

    for line in event_str.strip().split("\n"):
        if line.startswith("event:"):
            event_type = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())

    if not data_lines:
        return results

    data_str = "\n".join(data_lines)
    if data_str == "[DONE]":
        results.append({"type": "done"})
        return results

    try:
        data = json.loads(data_str)
    except json.JSONDecodeError:
        if data_str.strip():
            results.append({"type": "text", "text": data_str})
        return results

    # 空path事件 = 新消息或状态变更
    if not data.get("path"):
        if "author" in data:
            role = data.get("author", {}).get("role", "")
            name = data.get("author", {}).get("name", "")
            status = data.get("status", "")
            current_role = role

            if role == "tool":
                # 工具结果消息开始
                pass
            elif role == "assistant":
                # 检查是否有完整content（非空）
                content = data.get("content", {})
                parts = content.get("content_parts", [])
                for part in parts:
                    if isinstance(part, dict) and part.get("text"):
                        text_buf += part["text"]

        # summary类型
        if data.get("type") == "summary":
            results.append({"type": "summary", "text": data.get("content", "")})
        elif data.get("type") == "stream_complete":
            results.append({"type": "done"})

        results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                        "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                        "tool_name": tool_name, "current_role": current_role})
        return results

    path = data["path"]
    op = data.get("op", "")
    val = data.get("value", "")

    # Reasoning内容
    if "reasoning_content" in path and op == "append":
        reasoning_buf += val
        results.append({"type": "reasoning", "text": val})
        results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                        "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                        "tool_name": tool_name, "current_role": current_role})
        return results

    # 工具调用
    if "/tool_calls/" in path:
        if op == "add" and isinstance(val, dict):
            fn = val.get("func", {})
            tool_name = fn.get("name", "")
            results.append({"type": "tool_call_start", "name": tool_name})
        elif "arguments" in path and op == "append":
            tool_args_buf += val
            results.append({"type": "tool_call_delta", "text": val})
        elif "streaming" in path and op == "replace" and val is False:
            # 工具调用结束，尝试解析完整参数
            try:
                args = json.loads(tool_args_buf)
                results.append({"type": "tool_call_end", "name": tool_name, "arguments": args})
            except json.JSONDecodeError:
                results.append({"type": "tool_call_end", "name": tool_name, "raw_args": tool_args_buf})
            tool_args_buf = ""

        results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                        "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                        "tool_name": tool_name, "current_role": current_role})
        return results

    # 文本内容
    if "content_parts/" in path and "text" in path and op == "append":
        # 检查是否是工具结果（含history_id，可能双重编码）
        if isinstance(val, str) and "history_id" in val:
            hid = _extract_history_id(val)
            if hid:
                history_ids.append(hid)
                results.append({"type": "image_pending", "history_id": hid})
                results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                                "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                                "tool_name": tool_name, "current_role": current_role,
                                "history_id": hid})
                return results

        text_buf += val
        results.append({"type": "text", "text": val})
        results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                        "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                        "tool_name": tool_name, "current_role": current_role})
        return results

    # status变更
    if path.endswith("/status") and op == "replace":
        results.append({"type": "status", "status": val})

    results.append({"type": "_update_state", "reasoning_buf": reasoning_buf,
                    "text_buf": text_buf, "tool_args_buf": tool_args_buf,
                    "tool_name": tool_name, "current_role": current_role})
    return results


def _extract_history_id(val: str) -> str:
    """Extract history_id from tool result (handles double-encoded JSON)"""
    try:
        data = json.loads(val)
        if isinstance(data, dict):
            inner = data.get("data", data)
            if isinstance(inner, str):
                inner = json.loads(inner)
            hid = inner.get("history_id", "")
            if hid:
                return str(hid)
            inner2 = inner.get("data", {})
            if isinstance(inner2, str):
                inner2 = json.loads(inner2)
            hid = inner2.get("history_id", "")
            if hid:
                return str(hid)
    except (json.JSONDecodeError, AttributeError, TypeError):
        pass
    import re
    m = re.search(r'"history_id"\s*:\s*"?(\d+)"?', val)
    if m:
        return m.group(1)
    return ""


def resolve_image_urls(client, history_ids: list) -> list:
    """通过history_id查询实际图片URL"""
    if not history_ids:
        return []
    extra_params = {"da_version": "3.3.17", "os": "linux", "web_component_open_flag": "1",
                    "aid": "513695", "device_platform": "web"}
    body = {"history_ids": history_ids, "http_common_info": {"aid": 513695}}
    r = client.signed_post("/mweb/v1/get_history_by_ids", body, extra_params=extra_params)
    data = r.get("data", {})

    urls = []
    for hid in history_ids:
        item = data.get(hid, {})
        for it in item.get("item_list", []):
            image = it.get("image", {})
            large = image.get("large_images", [])
            if large:
                urls.append({
                    "url": large[0].get("image_url", ""),
                    "width": large[0].get("width", 0),
                    "height": large[0].get("height", 0),
                })
                continue
            # fallback: cover_url
            cover = it.get("common_attr", {}).get("cover_url", "")
            if cover:
                urls.append({"url": cover, "width": 0, "height": 0})
    return urls
