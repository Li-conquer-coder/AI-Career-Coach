# AI Career Coach Agent — 人生规划智能体

基于大语言模型（LLM）构建的个性化 AI 导师后端服务，旨在为大学生提供务实的职业规划与情绪疏导支持。项目具备**长期记忆、多用户数据隔离、流式交互以及自主工具调用**等能力。

## ✨ 核心功能（Features）

- **🛠️ 真实工具调用（Function Calling）**：模型可在对话中自主调用 4 个工具——创建任务、查询任务状态、标记任务完成、检索历史对话。参数用 Pydantic 校验，非法输入返回结构化错误（`invalid_arguments`）而不是 500；单个工具执行 5 秒超时，超时重试一次。
- **⚡ 规范 SSE 流式输出**：`data: {"content": "..."}` 逐段推送，`data: {"done": true}` 结束，异常时发送 `event: error`；客户端中途断开后停止推送，但已生成内容仍会落库。
- **🧠 长期记忆管理（Memory）**：按 `user_id` 在 SQL 层过滤对话历史，倒序取最近 N 条作为上下文，在保证连贯性的同时控制 Token 成本。
- **🛡️ 多用户数据隔离（Multi-User Isolation）**：对话与任务查询都以 `user_id` 为条件，跨用户查询返回 `task_not_found`，越权判定放在数据访问层。
- **🏗️ 分层架构（Layered Architecture）**：Router / 工具层 / CRUD 分离。新增一个工具只需要改工具层，路由不用动。
- **🔒 配置隔离（Configuration Security）**：使用 `python-dotenv` 管理 API Key，密钥不进入代码与仓库。

## 🛠️ 技术栈（Tech Stack）

| 技术类别 | 使用技术 |
| --- | --- |
| 编程语言 | Python 3.10+ |
| 后端框架 | FastAPI |
| 数据库 | MySQL 8.0 |
| ORM | SQLAlchemy |
| 大模型交互 | AsyncOpenAI SDK、DeepSeek API |
| 流式响应 | Server-Sent Events（SSE）、StreamingResponse |
| 前端交互 | Gradio |
| 环境配置 | python-dotenv |

## 📂 项目结构（Project Structure）

```text
AI-Career-Coach/
├── crud/                  # 数据访问层：封装数据库 CRUD
│   ├── chat.py
│   └── task.py
├── db/                    # 数据库连接与会话配置
│   └── session.py
├── models/                # SQLAlchemy 数据模型
│   ├── chat.py
│   └── task.py
├── routers/               # FastAPI 路由
│   └── chat.py
├── tools/                 # 工具层：参数模型 + 工具实现 + 执行层
│   └── career_tools.py
├── .env                   # 环境变量配置（不提交至 Git）
├── .gitignore             # Git 忽略规则
├── main.py                # FastAPI 应用入口
├── requirements.txt       # Python 依赖清单
├── ui_app.py              # Gradio 测试前端
└── README.md              # 项目说明文档
```

## 🔧 工具与 SSE 协议

### 工具清单

| 工具 | 参数 | 作用 |
| --- | --- | --- |
| `create_task` | `title`、`due_date`（YYYY-MM-DD）、`priority`（low/medium/high） | 新建任务并写入 `career_tasks` |
| `get_task_status` | `task_id` | 按 `user_id + task_id` 查询任务 |
| `complete_task` | `task_id` | 把任务状态改为 `done` |
| `search_history` | `query`、`limit`（1–20） | 在当前用户历史对话里按关键词检索 |

### 错误契约

工具执行失败不会抛给模型，而是返回结构化 JSON，模型可以据此向用户解释：

```json
{"ok": false, "error": "invalid_arguments", "message": "参数校验失败", "issues": [{"field": "due_date", "message": "..."}]}
{"ok": false, "error": "task_not_found", "message": "任务 12 不存在或不属于当前用户"}
{"ok": false, "error": "tool_timeout", "message": "工具执行超过 5 秒"}
```

### SSE 事件格式

```text
data: {"content": "建好了"}

data: {"done": true}
```

出错时：

```text
event: error
data: {"error": "..."}
```

调用示例：

```bash
curl -N -X POST http://127.0.0.1:8000/chat/ \
  -H "Content-Type: application/json" \
  -d '{"user_id":"demo_user","message":"帮我建一个明天复习 FastAPI 的任务"}'
```

## 🚀 快速启动（Quick Start）

### 1. 克隆仓库

```bash
git clone https://github.com/Li-conquer-coder/AI-Career-Coach.git
cd AI-Career-Coach
```

### 2. 创建并激活虚拟环境

**Windows（PowerShell）：**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

如果使用 Windows CMD：

```bat
.venv\Scripts\activate.bat
```

**macOS / Linux：**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
```

### 4. 配置环境变量

在项目根目录下创建 `.env` 文件，并配置 DeepSeek API Key：

```dotenv
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxxxxxx
```

请将示例值替换为你自己的 API Key。**不要将真实 API Key 提交到 GitHub。**

### 5. 初始化数据库

确保本地 MySQL 服务已经启动，并创建名为 `agent_db` 的数据库。

例如，登录 MySQL 后执行：

```sql
CREATE DATABASE agent_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
```

启动后端服务时，`main.py` 会通过 SQLAlchemy 的 `Base.metadata.create_all` 自动创建 `chat_messages` 和 `career_tasks` 两张表（已存在的表不会被改动）。

如果 MySQL 是手动安装的，建议设置开机自启，避免每次重启后服务连不上：

```powershell
sc.exe config MySQL80 start= auto
```

请根据 `db/session.py` 中的实际配置，确认数据库连接地址、用户名、密码及数据库名称正确。

### 6. 启动后端服务

在项目根目录下运行：

```bash
uvicorn main:app --reload
```

启动成功后，可以通过以下地址访问 FastAPI 自动生成的接口文档：

- **Swagger UI：** http://127.0.0.1:8000/docs
- **ReDoc：** http://127.0.0.1:8000/redoc

你可以在接口文档中查看 API 定义并测试接口。

### 7. 启动前端界面（可选）

保持后端服务运行，打开一个新的终端，并进入项目根目录：

```bash
python ui_app.py
```

启动成功后，根据终端输出访问 Gradio Web 界面，默认地址通常为：

http://127.0.0.1:7860

## ⚠️ 已知限制（Known Limitations）

- **单轮工具调用**：模型一次请求只处理一轮 `tool_calls`，不会连续多轮调用；多步任务需要用户再发一条消息。
- **去重靠时间窗**：`create_task` 用 60 秒时间窗去重，没有幂等键。生产环境应在 `(user_id, idempotency_key)` 上建唯一索引。
- **非工具回答一次性推送**：第一轮非流式拿到完整内容，因此普通回答不是逐字流，而是一次性显示。
- **未接入鉴权**：`user_id` 由前端生成，生产环境需要接入真实登录态。

## 🔐 安全说明（Security）

- 不要将 `.env` 文件、真实 API Key 或数据库密码提交至 GitHub。
- 建议在 `.gitignore` 中加入以下规则：

```gitignore
.env
.venv/
__pycache__/
*.py[cod]
```

- 多用户数据隔离依赖后端对用户身份和数据访问权限的正确校验。生产环境中应进一步结合可靠的身份认证机制，避免仅依赖前端生成的 UUID 作为用户身份凭证。

## 📌 项目说明（Project Notes）

本项目是一个面向大学生职业规划与成长复盘场景的 AI Agent 后端实践项目，重点探索大语言模型接入、对话历史管理、流式响应、工具调用及后端分层架构设计。

