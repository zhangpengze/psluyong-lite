"""期刊统计统一读取标准实体；早期未归属记录仍可退回原始名称。"""

from sqlalchemy import func, select

from ..models import Journal, JournalAlias, Record


def journal_column():
    name = (
        select(Journal.name).where(Journal.id == Record.journal_id)
        .correlate(Record).scalar_subquery()
    )
    aliased = (
        select(Journal.name)
        .join(JournalAlias, JournalAlias.journal_id == Journal.id)
        .where(func.lower(JournalAlias.alias) == func.lower(Record.journal_name))
        .correlate(Record)
        .scalar_subquery()
    )
    return func.coalesce(func.nullif(name, ""), aliased, Record.journal_name)


def journal_label():
    """展示与分组用的期刊名：NULL 一律折成空串。

    Record.journal_name 允许 NULL（早期库与外部写入），journal_column() 因此
    可能返回 NULL。凡是把名称当排序键、字典键或 Counter 键的地方都必须用这个
    版本：混入 None 会让 sorted() 抛 TypeError 整页 500，也会让同一批数据在
    首页（""）与报表（null）之间对不上账。等值筛选仍用 journal_column()。
    """
    return func.coalesce(journal_column(), "")
