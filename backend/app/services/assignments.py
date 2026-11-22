"""ルーレット項目（assignments）の進捗を変える唯一の入り口。

進捗を変える処理（振り返りの「終わった」・一覧の編集・「今日を始める」の「終わった」・必須のチェック・
スマホの課題メモ）はすべて set_progress を通す。Notion の項目が 100% になったら、同じトランザクションの中で
Notion への書き戻し待ちに足す（notion_writeback.note_progress。commit の後に裏で送る）。
Notion からの取り込み（notion_sync.apply_tasks）は Notion に合わせるだけなので、ここを通さない。
"""
from sqlalchemy.orm import Session

from .. import models, notion_writeback


def set_progress(db: Session, asg: models.Assignment, progress: int) -> None:
    """進捗を 0〜100 にして書く（commit は呼び出し側）"""
    old = asg.progress
    new = max(0, min(100, int(progress or 0)))
    asg.progress = new
    if old != new:
        notion_writeback.note_progress(db, asg, old, new)
