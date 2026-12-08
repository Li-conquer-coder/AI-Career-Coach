"""工具层：把「模型想做的事」翻译成「数据库操作」，再把结果包成 JSON 文本。

阶段 2 的分工：
- 样板（已写好）：参数模型、TOOLS 声明、get_task_status、execute_tool 骨架。
- TODO（留给你）：create_task、search_history、_invoke 里的「5 秒超时 + 重试一次」。

为什么工具层和路由分开：
路由只负责「让模型决定调什么、把结果喂回去」，工具层负责「参数是否合法、数据库怎么写、
出错怎么表达」。以后加第 4 个工具，或者把工具换成 RAG，都不用动路由。
"""

import asyncio
import json
from datetime import date
from email import message
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session
from sqlalchemy.testing import db

from crud import chat as crud_chat  # noqa: F401  search_history 会用到
from crud import task as crud_task
from db.session import SessionLocal


# ---------------------------------------------------------------------------
# 1. 参数模型
#
# 一个模型干两件事：校验模型传来的参数，以及生成给模型看的 JSON Schema。
# 只写一份，就不会出现「说明书说能传 A，代码只认 B」的漂移。
# ---------------------------------------------------------------------------

class CreateTaskArgs(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] = Field(..., description="任务标题，例如「复习 FastAPI 的依赖注入」。")
    due_date: date = Field(
        ...,
        description=(
            "任务截止日期，必须传 YYYY-MM-DD 格式的绝对日期（例如 2026-12-04）。"
            "不要传「明天」「下周」这类相对说法，调用前先把它换算成具体日期。"
        ),
    )
    priority: Literal["low", "medium", "high"] = Field(
        default="medium", description="优先级，只能是 low / medium / high。"
    )


class GetTaskStatusArgs(BaseModel):
    task_id: int = Field(..., gt=0, description="任务 ID，来自 create_task 返回的 task_id。")


class CompleteTaskArgs(BaseModel):
    task_id: int = Field(..., gt=0, description="要标记为完成的任务 ID。")


class SearchHistoryArgs(BaseModel):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ] = Field(..., description="要检索的关键词，例如「FastAPI」。")
    limit: int = Field(
        default=5, ge=1, le=20, description="最多返回几条，默认 5，最多 20。"
    )


# ---------------------------------------------------------------------------
# 2. 给模型看的工具声明
#
# parameters 直接由 model_json_schema() 生成：模型看到的就是校验规则本身。
# ---------------------------------------------------------------------------

def _tool(name: str, description: str, model: type[BaseModel]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": model.model_json_schema(),
        },
    }


TOOLS = [
    _tool(
        "create_task",
        "创建一条学习/求职任务并写入数据库。用户说「帮我建一个…任务」「提醒我明天…」时调用。",
        CreateTaskArgs,
    ),
    _tool(
        "get_task_status",
        "按任务 ID 查询当前用户的任务详情和状态。用户问「任务 3 怎么样了」时调用。",
        GetTaskStatusArgs,
    ),
    _tool(
        "complete_task",
        "把某个任务标记为已完成。用户说「任务 3 做完了」「帮我标记完成」时调用。",
        CompleteTaskArgs,
    ),
    _tool(
        "search_history",
        "在当前用户的历史对话里按关键词检索。用户问「我之前说过什么关于…」时调用。",
        SearchHistoryArgs,
    ),
]


# ---------------------------------------------------------------------------
# 3. 结果包装
# ---------------------------------------------------------------------------

def _error(code: str, message: str, issues: list[dict[str, Any]] | None = None) -> str:
    payload: dict[str, Any] = {"ok": False, "error": code, "message": message}
    if issues:
        payload["issues"] = issues
    return json.dumps(payload, ensure_ascii=False)


def _issues(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {"field": ".".join(str(part) for part in err["loc"]), "message": err["msg"]}
        for err in exc.errors()
    ]


def _task_to_dict(task) -> dict[str, Any]:
    """在 session 还开着的时候把 ORM 对象拍平成 dict。

    commit 之后再 close，对象就 detached 了，访问字段会抛 DetachedInstanceError。
    """
    return {
        "task_id": task.id,
        "title": task.title,
        "due_date": task.due_date.isoformat(),
        "priority": task.priority,
        "status": task.status,
        "created_at": task.created_at.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------------------
# 4. 各工具的实现
# ---------------------------------------------------------------------------

def _get_task_status_sync(user_id: str, args: GetTaskStatusArgs) -> dict[str, Any]:
    db: Session = SessionLocal()
    try:
        task = crud_task.get_task_by_id(db, user_id=user_id, task_id=args.task_id)
        if task is None:
            return {
                "ok": False,
                "error": "task_not_found",
                "message": f"任务 {args.task_id} 不存在或不属于当前用户",
            }
        return {"ok": True, "task": _task_to_dict(task)}
    finally:
        db.close()


async def _get_task_status(user_id: str, args: GetTaskStatusArgs) -> dict[str, Any]:
    # 同步数据库调用丢进线程，避免阻塞事件循环；这也是能对它加超时的前提。
    return await asyncio.to_thread(_get_task_status_sync, user_id, args)


async def _create_task(user_id: str, args: CreateTaskArgs) -> dict[str, Any]:
    """创建任务：去重 → 插入 → 返回。

    返回形状：
        {"ok": True, "task_id": 12, "title": "...", "due_date": "2026-12-04",
         "priority": "medium", "status": "pending", "source": "career_tools"}
    命中去重窗口时，多一个 "deduplicated": True。
    """

    # 里面这层是普通同步函数：SQLAlchemy 的 Session 是同步的，没有 async 版本。
    def _work() -> dict[str, Any]:
        # 自己开一个连接，不复用请求作用域的 db。
        db = SessionLocal()
        try:
            # 第 1 步：查 5 秒内有没有同用户、同标题、同截止日期的任务。
            # 有就说明"上一次其实插成功了，只是超时没等到返回"，直接复用。
            existing = crud_task.find_recent_task(
                db,
                user_id=user_id,
                title=args.title,
                due_date=args.due_date,
                within_seconds=5,
            )
            if existing is not None:
                # ** 是"把字典摊开"：{**{"a":1}, "b":2} 等于 {"a":1,"b":2}
                return {
                    "ok": True,
                    **_task_to_dict(existing),
                    "deduplicated": True,
                    "source": "career_tools",
                }

            # 第 2 步：没有重复，真正插入。crud 里已经 commit + refresh 过了。
            task = crud_task.create_task(
                db,
                user_id=user_id,
                title=args.title,
                due_date=args.due_date,
                priority=args.priority,
            )

            # 第 3 步：在 db.close() 之前把字段拍成 dict。
            # 这里一返回，finally 就会关连接，之后再读 task.title 会报 DetachedInstanceError。
            return {"ok": True, **_task_to_dict(task), "source": "career_tools"}
        finally:
            # 不管成功、失败还是抛异常，连接都会关掉。
            db.close()

    # 同步的 _work 丢进线程跑：不阻塞事件循环，也为以后加 5 秒超时留好位置。
    return await asyncio.to_thread(_work)


async def _search_history(user_id: str, args: SearchHistoryArgs) -> dict[str, Any]:
    """检索当前用户的历史消息，按时间倒序返回。

    返回形状：
        {"ok": True, "count": 2, "results": [
            {"role": "user", "content": "...", "created_at": "2026-12-03 16:00:00"}
        ]}
    查不到时 count 为 0、results 为空列表，不要返回错误。
    """

    def _work() -> dict[str, Any]:
        db = SessionLocal()
        try:
            messages = crud_chat.search_messages(
                db, user_id=user_id, query=args.query, limit=args.limit
            )
            # 在 db.close() 之前把 ORM 对象拍成 dict，否则 detached 后会报错。
            results = [
                {
                    "role": m.role,
                    "content": m.content,
                    "created_at": m.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                }
                for m in messages
            ]
            return {"ok": True, "count": len(results), "results": results}
        finally:
            db.close()

    return await asyncio.to_thread(_work)


async def _complete_task(user_id: str, args: CompleteTaskArgs) -> dict[str, Any]:
    """把任务状态改成 done。

    成功时返回：
        {"ok": True, "task": {"task_id": 4, ..., "status": "done"}}
    任务不存在或不属于当前用户时返回：
        {"ok": False, "error": "task_not_found", "message": "..."}
    """

    def _work() -> dict[str, Any]:
        db = SessionLocal()
        try:
            task = crud_task.update_task_status(
                db, user_id=user_id, task_id=args.task_id, status="done"
            )
            if task is None:
                return {
                    "ok": False,
                    "error": "task_not_found",
                    "message": f"任务 {args.task_id} 不存在或不属于当前用户",
                }
            return {"ok": True, "task": _task_to_dict(task)}
        finally:
            db.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# 5. 执行层
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, tuple[type[BaseModel], Any]] = {
    "create_task": (CreateTaskArgs, _create_task),
    "get_task_status": (GetTaskStatusArgs, _get_task_status),
    "search_history": (SearchHistoryArgs, _search_history),
    "complete_task": (CompleteTaskArgs, _complete_task),
}


async def _invoke(handler, user_id: str, args: BaseModel) -> dict[str, Any]:
    """执行单个工具调用：每次最多 5 秒，超时重试一次。

    只对超时重试：数据库报错、参数错误这类注定失败的异常重试没有意义，
    直接往上抛，由 execute_tool 转成 tool_error。
    """
    try:
        return await asyncio.wait_for(handler(user_id, args), timeout=5)
    except asyncio.TimeoutError:
        try:
            return await asyncio.wait_for(handler(user_id, args), timeout=5)
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "error": "tool_timeout",
                "message": "工具执行超过 5 秒",
            }


async def execute_tool(name: str, raw_arguments: str, user_id: str) -> str:
    """路由层唯一入口：任何情况下都返回 JSON 字符串，绝不抛异常。

    user_id 来自请求，不来自模型参数 —— 模型无权决定「以谁的身份」操作。
    """
    spec = _HANDLERS.get(name)
    if spec is None:
        return _error("unknown_tool", f"未知工具: {name}")

    args_model, handler = spec

    try:
        raw = json.loads(raw_arguments) if raw_arguments and raw_arguments.strip() else {}
    except json.JSONDecodeError as exc:
        return _error(
            "invalid_arguments",
            "参数不是合法的 JSON",
            [{"field": "arguments", "message": str(exc)}],
        )

    if not isinstance(raw, dict):
        return _error(
            "invalid_arguments",
            "参数必须是一个 JSON 对象",
            [{"field": "arguments", "message": "expected a JSON object"}],
        )

    try:
        args = args_model.model_validate(raw)
    except ValidationError as exc:
        return _error("invalid_arguments", "参数校验失败", _issues(exc))

    try:
        result = await _invoke(handler, user_id, args)
    except Exception as exc:  # noqa: BLE001  工具层兜底：任何异常都变成可读结果
        return _error("tool_error", str(exc))

    return json.dumps(result, ensure_ascii=False)
