from fastapi import FastAPI
from routers import chat
from db.session import engine, Base
from models import chat as chat_model
# 必须在 create_all 之前 import：create_all 只认识已经注册到 Base.metadata 的表，
# 漏掉这一行 career_tasks 永远不会被创建（而 chat_messages 已存在，不会报错）。
from models import task as task_model  # noqa: F401


Base.metadata.create_all(bind=engine)

app = FastAPI(title = "AI赛博导师")

app.include_router(chat.router)

@app.get("/")
async def read_root():
    return {"message": "AI助手已启动"}