"""别名用于把早期自由填写的名称归到代理实体；原始记录仍保留全文。"""

from sqlalchemy import func, or_, select

from ..db import db
from ..models import PartnerAlias, Partner, Record, STATUS_SUCCESS


def partner_column():
    entity = (
        select(Partner.name).where(Partner.id == Record.partner_id)
        .correlate(Record).scalar_subquery()
    )
    mapped = (
        select(PartnerAlias.canonical)
        .where(func.lower(PartnerAlias.alias) == func.lower(Record.partner_name))
        .correlate(Record)
        .scalar_subquery()
    )
    return func.coalesce(entity, mapped, Record.partner_name)


def canonical_name(name):
    """返回数据库中的标准名称；名称比较不依赖英文大小写。

    比较必须两侧都交给 SQL 的 lower()：SQLite 的 lower() 只折叠 ASCII，
    Python 侧再用 casefold()/lower() 折叠非 ASCII 就会对不上（"ÄÖÜ" 这类
    名称永远查不到）。与 partner_column() 里 DB 对 DB 的比较保持同一写法。
    """
    if not name:
        return name
    mapping = PartnerAlias.query.filter(func.lower(PartnerAlias.alias) == func.lower(name)).first()
    if mapping:
        return mapping.canonical
    partner = Partner.query.filter(func.lower(Partner.name) == func.lower(name)).first()
    return partner.name if partner else name


def change_alias(alias, canonical, remove):
    """只允许单层合并；调用方提交时同时写入操作日志。"""
    if not alias or not canonical or alias == canonical:
        raise ValueError("请选择两个不同的代理名称")
    alias = alias.strip()
    canonical = canonical.strip()
    if not alias or not canonical or alias.casefold() == canonical.casefold():
        raise ValueError("请选择两个不同的代理名称")
    # SQLite 先取得写锁，避免同时提交 A→B 和 B→A 时都通过检查。
    if db.engine.dialect.name == "sqlite":
        db.session.execute(db.update(PartnerAlias).where(db.false()).values(canonical=canonical))
    existing = PartnerAlias.query.filter(func.lower(PartnerAlias.alias) == func.lower(alias)).first()
    if remove:
        if not existing or existing.kind != "merge" or existing.canonical != canonical:
            raise ValueError("合并关系已变化，请刷新后重试")
        alias_partner = Partner.query.filter(db.func.lower(Partner.name) == func.lower(alias)).first()
        if alias_partner is None:
            alias_partner = Partner(name=alias)
            db.session.add(alias_partner)
            db.session.flush()
        partner = Partner.query.filter(db.func.lower(Partner.name) == func.lower(canonical)).first()
        if partner is not None:
            Record.query.filter(
                Record.partner_id == partner.id,
                db.func.lower(Record.partner_name) == func.lower(alias),
            ).update({Record.partner_id: alias_partner.id}, synchronize_session=False)
        db.session.delete(existing)
        return
    duplicate_alias = PartnerAlias.query.filter(func.lower(PartnerAlias.alias) == func.lower(canonical)).first()
    if existing or duplicate_alias or PartnerAlias.query.filter_by(canonical=alias).first():
        raise ValueError("名称已合并或已有别名，请先解除原关系")
    names = db.session.query(Record.partner_name).filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        or_(
            func.lower(Record.partner_name) == func.lower(alias),
            func.lower(Record.partner_name) == func.lower(canonical),
        ),
    ).distinct().all()
    if len(names) != 2:
        raise ValueError("只能合并有有效记录的代理名称")
    db.session.add(PartnerAlias(alias=alias, canonical=canonical, kind="merge"))
    # 现有记录归入同一实体；名称快照原样保留，统计立即合并。
    # 旧库/历史导入可能只有标准名称文本而没有 Partner 行。合并关系不能因为
    # 主实体缺失而只改别名文本、留下 partner_id 仍指向原实体（partner_column
    # 会优先读取该 ID，统计实际上没有合并）。
    canonical_partner = Partner.query.filter(func.lower(Partner.name) == func.lower(canonical)).first()
    if canonical_partner is None:
        canonical_partner = Partner(name=canonical)
        db.session.add(canonical_partner)
        db.session.flush()
    Record.query.filter(func.lower(Record.partner_name) == func.lower(alias)).update(
        {Record.partner_id: canonical_partner.id}, synchronize_session=False
    )
