import json
import logging
import os
from datetime import datetime

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel
from sqlalchemy.orm import Session

from crud import chat as crud_chat
from db.session import SessionLocal, get_db
from tools.career_tools import TOOLS, execute_tool

load_dotenv()
router = APIRouter(prefix="/chat", tags=["AI导师"])
logger = logging.getLogger(__name__)

client = AsyncOpenAI(api_key=os.getenv("DEEPSEEK_API_KEY"), base_url="https://api.deepseek.com")

SYSTEM_PROMPT = """
你是一个务实、温柔、懂年轻人技术路线的赛博导师。
你知道用户是一个211大二学生，正在死磕 FastAPI 和 AI Agent，目标是找大厂实习。
当用户跟你说话时：
1. 绝对不熬空洞的鸡汤。
2. 先共情他的情绪，然后给出极其具体的、可执行的微小行动清单。
3. 需要建任务、查任务、搜历史对话时调用工具，不要编造任务 ID。
"""


class ChatRequest(BaseModel):
    message: str
    user_id: str


def _system_message() -> str:
    """每次请求现算日期，模型才能把「明天」换算成具体日期。"""
    today = datetime.now().strftime("%Y-%m-%d")
    return f"{SYSTEM_PROMPT}\n今天是 {today}。用户说「明天」「下周」时，先换算成具体日期再调用工具。"


def _sse(payload: dict, event: str | None = None) -> str:
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _save_assistant(user_id: str, content: str) -> None:
    """落库用独立的 Session，不依赖请求作用域的 db。

    实测（FastAPI 0.150 + Starlette 1.9）：yield 依赖的清理发生在流式响应结束之后，
    所以这里理论上也能复用请求的 db。但不同 FastAPI 版本的清理时机变过，而且流式
    期间长期占着请求级 session 会把连接绑在请求上；独立 Session 让落库与 HTTP 生命
    周期解耦，工具层也能脱离 HTTP 单独调用。
    同步写库放在 finally 里，客户端断开（生成器被取消）时也能执行。
    """
    if not content:
        return
    db = SessionLocal()
    try:
        crud_chat.create_chat_message(db, user_id=user_id, role="assistant", content=content)
    except Exception:
        # 落库失败不应该影响已经推给客户端的内容，但必须留下日志，
        # 否则像「content 超长插入失败」这种问题会被静默吞掉。
        logger.exception("保存 assistant 消息失败：user_id=%s", user_id)
    finally:
        db.close()


@router.post("/")
async def chat(payload: ChatRequest, request: Request, db: Session = Depends(get_db)):
    # 1. 先落用户消息。此时请求作用域的 db 还活着。
    crud_chat.create_chat_message(
        db, user_id=payload.user_id, role="user", content=payload.message
    )
    recent = crud_chat.get_recent_messages(db, user_id=payload.user_id, limit=10)

    messages = [{"role": "system", "content": _system_message()}]
    messages.extend({"role": m.role, "content": m.content} for m in recent)

    # 2. 第一轮非流式：让模型决定要不要调工具。
    #    非流式是因为要一次性拿到完整的 tool_calls，流式里拼 tool_calls 容易出错。
    first = await client.chat.completions.create(
        model="deepseek-chat",
        messages=messages,
        tools=TOOLS,
        stream=False,
    )
    reply = first.choices[0].message

    if reply.tool_calls:
        # assistant 消息必须原样带回 tool_calls，模型才知道后面这些 tool 结果是给谁的
        messages.append(reply.model_dump(exclude_none=True))
        for call in reply.tool_calls:
            # user_id 只从请求来，模型无权指定以谁的身份操作
            result = await execute_tool(
                call.function.name, call.function.arguments, payload.user_id
            )
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": result}
            )
        precomputed = ""
    else:
        # 没有工具调用：第一轮已经拿到完整回答，不用再请求一次
        precomputed = reply.content or ""

    async def event_stream():
        full_reply = ""
        disconnected = False
        try:
            if precomputed:
                full_reply = precomputed
                yield _sse({"content": precomputed})

            if reply.tool_calls:
                # 3. 第二轮流式：把工具结果交给模型，边生成边推
                stream = await client.chat.completions.create(
                    model="deepseek-chat",
                    messages=messages,
                    stream=True,
                )
                async for chunk in stream:
                    if await request.is_disconnected():
                        disconnected = True
                        break
                    delta = chunk.choices[0].delta.content
                    if delta:
                        full_reply += delta
                        yield _sse({"content": delta})

            if not disconnected:
                yield _sse({"done": True})
        except Exception as exc:  # noqa: BLE001
            yield _sse({"error": str(exc)}, event="error")
        finally:
            # 无论正常结束、报错还是客户端断开，已生成的内容都要落库
            _save_assistant(payload.user_id, full_reply)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
