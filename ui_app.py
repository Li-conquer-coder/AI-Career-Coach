import json
import uuid

import gradio as gr
import requests

# 生成一个随机的用户ID（取前8位），用于多用户隔离
my_user_id = str(uuid.uuid4())[:8]

BACKEND_URL = "http://127.0.0.1:8000/chat/"


def chat_with_agent(message, history):
    """把后端的 SSE 事件流解析成 Gradio 能逐段显示的文本。

    后端每个事件形如：
        data: {"content": "..."}
        data: {"done": true}
        event: error
        data: {"error": "..."}
    iter_lines 按行返回，空行是事件分隔符，这里只需要关心 data 行。
    """
    payload = {"user_id": my_user_id, "message": message}
    partial = ""

    try:
        with requests.post(BACKEND_URL, json=payload, stream=True, timeout=180) as response:
            response.raise_for_status()
            event = None
            for raw_line in response.iter_lines(decode_unicode=False):
                if raw_line is None:
                    continue
                line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
                if line.startswith("event: "):
                    event = line[len("event: "):].strip()
                    continue
                if not line.startswith("data: "):
                    continue

                try:
                    data = json.loads(line[len("data: "):])
                except json.JSONDecodeError:
                    continue

                if event == "error" or "error" in data:
                    partial += f"\n[服务端错误] {data.get('error', '未知错误')}"
                    yield partial
                    break
                if data.get("done"):
                    break
                if "content" in data:
                    partial += data["content"]
                    yield partial
    except requests.RequestException as exc:
        yield f"[连接后端失败] {exc}"


demo = gr.ChatInterface(
    fn=chat_with_agent,
    title="我的赛博导师",
    description=f"当前用户唯一识别码: {my_user_id}",
)

if __name__ == "__main__":
    demo.launch()
