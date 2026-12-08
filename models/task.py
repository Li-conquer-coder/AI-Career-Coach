from sqlalchemy import Column, Integer, String, Date, DateTime, Index
from datetime import datetime
from db.session import Base


class CareerTask(Base):
    """职业规划任务表。

    due_date 用 Date 而不是 String：日期在库里有类型，后续按日期排序/比较/统计
    都不需要再解析字符串；格式（YYYY-MM-DD）由工具层的 Pydantic 保证。
    priority / status 用 String 而不是数据库 ENUM：枚举值变更不需要 ALTER TABLE，
    取值范围由应用层（Pydantic Literal）校验，避免 Week 1 就被 DDL 迁移卡住。
    """

    __tablename__ = "career_tasks"

    id = Column(Integer, primary_key=True)
    # 不单独给 user_id 建索引：复合索引 (user_id, status) 的最左前缀已经能覆盖
    # 只按 user_id 过滤的查询，再建一个就是重复索引，白占写入开销。
    user_id = Column(String(50), nullable=False)
    title = Column(String(200), nullable=False)
    due_date = Column(Date, nullable=False)
    priority = Column(String(10), nullable=False, default="medium")
    status = Column(String(20), nullable=False, default="pending")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    __table_args__ = (
        # 查询几乎都是「先按 user_id 过滤，再看状态」，复合索引比两个单列索引更省。
        Index("ix_career_tasks_user_status", "user_id", "status"),
    )
