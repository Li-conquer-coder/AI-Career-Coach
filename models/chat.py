from sqlalchemy import Column,Integer,String,Text,DateTime
from datetime import datetime
from db.session import Base

class ChatMessage(Base):
    __tablename__ = 'chat_messages'
    id = Column(Integer,primary_key=True,index=True)
    user_id = Column(String(50),index=True,default="default_user")
    role = Column(String(20),nullable=False)
    # LLM 的长回复经常超过 2000 字符，VARCHAR(2000) 会直接插入失败；
    # 已有表已 ALTER 成 TEXT，这里保持一致，新环境 create_all 也建 TEXT。
    content = Column(Text,nullable=False)
    # 传函数本身而不是 datetime.now()：后者在 import 时只求值一次，
    # 同一进程里所有消息会共享同一个时间戳，"最近 N 条"的排序就失效了。
    # 只改 Python 侧默认值，CREATE TABLE 的 DDL 不变，不会动已有表。
    created_at = Column(DateTime,default=datetime.now)