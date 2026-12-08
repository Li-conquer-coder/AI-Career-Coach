from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from models import task
from models.task import CareerTask


def create_task(
    db: Session,
    user_id: str,
    title: str,
    due_date: date,
    priority: str = "medium",
) -> CareerTask:
    task = CareerTask(
        user_id=user_id,
        title=title,
        due_date=due_date,
        priority=priority,
        status="pending",
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def get_task_by_id(
    db: Session,
    user_id: str,
    task_id: int,
) -> Optional[CareerTask]:
    """按 user_id + task_id 查询。

    user_id 必须进 WHERE 条件，而不是查出来再在 Python 里比对：越权判定应该在
    数据访问层完成，调用方拿不到别人的行，也就没有后续误用的机会。
    """
    return (
        db.query(CareerTask)
        .filter(CareerTask.user_id == user_id, CareerTask.id == task_id)
        .first()
    )


def find_recent_task(
    db: Session,
    user_id: str,
    title: str,
    due_date: date,
    within_seconds: int = 60,
) -> Optional[CareerTask]:
    """找出 N 秒内刚创建的、内容一模一样的任务。

    用途：工具执行超时后会重试一次，但"超时"只是没等到返回值，INSERT 可能已经提交。
    重试前先用它探一下，命中就复用，避免同一件事插两行。
    只按"用户 + 标题 + 截止日期"判断，不按内容模糊匹配——宁可偶尔漏判，也不要把
    用户真想新建的第二个同名任务吞掉。
    """
    cutoff = datetime.now() - timedelta(seconds=within_seconds)
    return (
        db.query(CareerTask)
        .filter(
            CareerTask.user_id == user_id,
            CareerTask.title == title,
            CareerTask.due_date == due_date,
            CareerTask.created_at >= cutoff,
        )
        .order_by(CareerTask.id.desc())
        .first()
    )


def update_task_status(
    db: Session,
    user_id: str,
    task_id: int,
    status: str = "done",
) -> Optional[CareerTask]:
    """把任务状态改成 status，返回更新后的对象；不存在或不属于该用户返回 None。"""
    task = get_task_by_id(db, user_id, task_id)
    if task is None:
        return None
    task.status = status
    db.commit()
    db.refresh(task)
    return task
