# jimeng-web2api

即梦AI Web转API服务，提供HTTP API接口访问即梦图片/视频生成能力。

## 功能

- 🖼️ 文生图 / 图生图
- 🎬 文生视频 / 图生视频
- 🎭 动作模仿（omni_reference）
- 🔊 TTS语音合成
- 💬 Agent对话模式
- 📊 任务管理与轮询
- 🌐 Web管理界面

## 快速开始

```bash
# 安装依赖（零外部依赖，纯Python标准库）
python3 web_server.py --port 8899
```

## API接口

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/generate` | POST | 生成图片/视频 |
| `/api/task/{id}` | GET | 查询任务状态 |
| `/api/models` | GET | 获取可用模型列表 |
| `/api/tts` | POST | 语音合成 |
| `/api/agent` | POST | Agent对话 |

## 配置

配置文件：`~/.jimeng/config.json`

```json
{
  "sessionid": "your_session_id",
  "uid": "your_uid"
}
```

## 许可证

MIT
