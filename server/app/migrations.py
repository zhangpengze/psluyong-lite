"""轻量、可重复执行的 SQLite 结构升级。

``create_all`` 只会创建缺失的表，不会给已有表补列或修正索引。项目保存的是
长期业务记录，升级时既不能让旧库直接缺列报错，也不能为了升级清空旧库。

这里只做向后兼容的变更：

* 补齐模型中新增的列，并用模型默认值回填已有行；
* 删除被新规则替代的旧索引，并按当前模型重建名称相同但定义不同的索引；
* 不自动删列、改类型或改写已有业务值。
"""

from __future__ import annotations

import logging
import re

from flask import Flask
from sqlalchemy import inspect, or_, text

from .db import db

logger = logging.getLogger(__name__)

# 这些旧索引允许失败记录参与判重，或缺少后来加入的期刊/代理维度。保留任何
# 一个都会让应用层允许的写入被 SQLite 以 409/IntegrityError 拦掉。
_DEPRECATED_INDEXES = {
    "records": {
        "uq_records_date_author_title_active",
        "uq_records_date_employee_author_title_active",
        "uq_records_dedup_active",
        "uq_records_dedup_success",
        # 上一版把代理维度加入判重，但还没有稳定 journal_id；该索引会让
        # 同名模板分属两本期刊时被旧规则误拦。
        "uq_records_partner_success",
    }
}
_NO_DEFAULT = object()


def _scalar_default(column):
    default = column.default
    if default is None:
        return _NO_DEFAULT
    if default.is_scalar:
        return default.arg
    if default.is_callable:
        try:
            return default.arg()
        except TypeError:
            # SQLAlchemy 会把某些带上下文的 callable 包装成
            # CallableColumnDefault；历史补列没有 ORM ExecutionContext。
            return default.arg(None)
    return _NO_DEFAULT


def _normalize_sql(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).lower()


def _model_index_signature(index) -> tuple:
    columns = tuple(column.name for column in index.columns)
    where = index.dialect_options.get("sqlite", {}).get("where")
    return columns, bool(index.unique), _normalize_sql(str(where) if where is not None else "")


def _existing_index_signature(index: dict) -> tuple:
    columns = tuple(index.get("column_names") or ())
    where = (index.get("dialect_options") or {}).get("sqlite_where")
    return columns, bool(index.get("unique")), _normalize_sql(str(where) if where is not None else "")


def _backfill_record_entities() -> int:
    """把旧版只有自由文本名称的投稿归入稳定期刊/代理实体。

    不能只把新增列留空：旧记录的 ``journal_name`` 若为空，所有历史统计都会
    掉进“未填所属期刊”。旧版没有独立的所属期刊字段，因此对旧数据只能把
    当时的模板名同时作为所属期刊和期刊时间；这是一次性的、确定的历史映射。
    """
    from .models import Record
    from .services.directories import journal_ref, partner_ref

    changed = 0
    candidates = Record.query.filter(or_(
        Record.source_template_name == "",
        Record.source_partner_name == "",
        Record.journal_name == "",
        Record.journal_name.is_(None),
        Record.journal_id.is_(None),
        Record.partner_id.is_(None),
    )).order_by(Record.id).all()
    for record in candidates:
        before = (
            record.journal_id, record.partner_id, record.journal_name,
            record.source_template_name, record.source_partner_name,
        )
        template = (record.template_name or "").strip()
        journal_name = (record.journal_name or "").strip() or template
        partner_name = (record.partner_name or "").strip()

        if not record.source_template_name:
            record.source_template_name = template
        if not record.source_partner_name:
            record.source_partner_name = partner_name
        if not record.journal_name and journal_name:
            record.journal_name = journal_name

        journal = journal_ref(journal_name) if journal_name and record.journal_id is None else None
        partner = partner_ref(partner_name) if partner_name and record.partner_id is None else None
        if journal is not None:
            record.journal_id = journal.id
            record.journal_name = journal.name
        if partner is not None:
            record.partner_id = partner.id
        after = (
            record.journal_id, record.partner_id, record.journal_name,
            record.source_template_name, record.source_partner_name,
        )
        changed += int(before != after)
    if changed:
        db.session.commit()
    return changed


def run_migrations() -> list[str]:
    """补齐列/索引并返回本次实际执行的变更，供启动日志和回归测试使用。"""
    db.create_all()
    engine = db.engine
    inspector = inspect(engine)
    applied: list[str] = []

    for table in db.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue

        existing_columns = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_columns:
                continue
            column_type = column.type.compile(engine.dialect)
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}')
                )
                default = _scalar_default(column)
                if default is not _NO_DEFAULT:
                    connection.execute(
                        table.update()
                        .where(table.c[column.name].is_(None))
                        .values({column.name: default})
                    )
            applied.append(f"{table.name}.{column.name}")
            logger.warning("数据库升级：补齐列 %s.%s", table.name, column.name)

        if table.name == "records":
            # 放在建索引之前：若旧库存在仅大小写不同的名称，归入实体后应由
            # 新索引的确定性规则处理，而不是留下半升级状态。
            backfilled = _backfill_record_entities()
            if backfilled:
                applied.append(f"records.entities:backfill:{backfilled}")

        existing_indexes = {
            index["name"]: index
            for index in inspector.get_indexes(table.name)
            if index.get("name")
        }

        for name in _DEPRECATED_INDEXES.get(table.name, ()):
            if name not in existing_indexes:
                continue
            with engine.begin() as connection:
                connection.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
            existing_indexes.pop(name, None)
            applied.append(f"drop-index:{name}")

        if engine.dialect.name == "sqlite":
            # 同名索引可能换了列或 WHERE 谓词。只看名字会把旧去重规则一直
            # 留在生产库里，因此必须比较定义。
            with engine.begin() as connection:
                for index in table.indexes:
                    current = existing_indexes.get(index.name)
                    if current is not None and _existing_index_signature(current) == _model_index_signature(index):
                        continue
                    if current is not None:
                        connection.execute(text(f'DROP INDEX IF EXISTS "{index.name}"'))
                        applied.append(f"replace-index:{index.name}")
                    index.create(bind=connection)
                    if current is None:
                        applied.append(f"index:{index.name}")
        else:
            for index in table.indexes:
                if index.name not in existing_indexes:
                    index.create(engine)
                    applied.append(f"index:{index.name}")

    return applied


def init_database(app: Flask) -> None:
    """应用启动入口：建缺失表、升级已有结构，最后初始化管理员。"""
    from .models import init_seed

    run_migrations()
    init_seed(app)
