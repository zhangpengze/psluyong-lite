"""标准期刊与合作代理目录：名称只负责展示，记录通过稳定 ID 归属。"""

from __future__ import annotations

from sqlalchemy import func

from ..db import db
from ..models import Journal, JournalAlias, Partner, PartnerAlias, Record


def clean_name(value: object, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _find(model, name: str):
    return model.query.filter(func.lower(model.name) == name.casefold()).first()


def journal_ref(name: str, *, create: bool = True):
    """把提交时的名称归入期刊实体；重复提交复用同一个 ID。"""
    name = clean_name(name, 200)
    if not name:
        return None
    alias = JournalAlias.query.filter(func.lower(JournalAlias.alias) == name.casefold()).first()
    item = db.session.get(Journal, alias.journal_id) if alias else _find(Journal, name)
    if item is None and create:
        item = Journal(name=name)
        db.session.add(item)
        db.session.flush()
    return item


def partner_ref(name: str, *, create: bool = True):
    """先认标准名称和已有别名，再认历史记录中的标准名。"""
    from .partner_names import canonical_name

    name = clean_name(name, 100)
    if not name:
        return None
    mapping = PartnerAlias.query.filter(func.lower(PartnerAlias.alias) == name.casefold()).first()
    if mapping:
        item = _find(Partner, mapping.canonical)
        if item is not None:
            return item
    name = canonical_name(name) or name
    item = _find(Partner, name)
    if item is None and create:
        from ..models import Record as Submission

        historic = Submission.query.filter(Record.partner_name == name).first() or Submission.query.filter(
            func.lower(Submission.partner_name) == name.casefold()
        ).first()
        matched = db.session.get(Partner, historic.partner_id) if historic and historic.partner_id else None
        if matched is None:
            matched = Partner(name=historic.partner_name if historic else name)
            db.session.add(matched)
            db.session.flush()
        return matched
    return item


def rename_journal(item: Journal, name: str) -> None:
    name = clean_name(name, 200)
    if not name or (item.name != name and _find(Journal, name)):
        raise ValueError("期刊名称无效或已存在")
    old = item.name
    if old == name:
        return
    # 别名优先于标准名参与新投稿归属。若目标名已经指向另一期刊，放任改名
    # 会让新投稿继续落到旧别名目标，出现“目录已改名、新统计却进了别的刊”。
    incoming = JournalAlias.query.filter(
        func.lower(JournalAlias.alias) == name.casefold()
    ).first()
    if incoming is not None and incoming.journal_id != item.id:
        raise ValueError("目标期刊名称已被历史别名指向其他期刊")
    item.name = name
    if incoming is not None:
        # 目标名现在就是标准名，无需再保留指向自己的历史别名。
        db.session.delete(incoming)
    alias = JournalAlias.query.filter(func.lower(JournalAlias.alias) == old.casefold()).first()
    if alias is None:
        db.session.add(JournalAlias(alias=old, journal_id=item.id))
    else:
        alias.journal_id = item.id
    # 总览固定项按展示名保存；期刊改名后不平移，就会留下永远匹配不到的
    # 孤立星标。先清理目标名旧项，再整体迁移，避免同一账号同时存在两项。
    from ..models import OverviewPin

    OverviewPin.query.filter_by(kind="journal", name=name).delete(synchronize_session=False)
    OverviewPin.query.filter_by(kind="journal", name=old).update(
        {OverviewPin.name: name}, synchronize_session=False
    )


def rename_partner(item: Partner, name: str) -> None:
    name = clean_name(name, 100)
    if not name or (item.name != name and _find(Partner, name)):
        raise ValueError("合作代理名称无效或已存在")
    old = item.name
    if old == name:
        return
    # 与期刊相同：别名会在 partner_ref 中先于标准名命中。目标名若正指向
    # 别家，必须拒绝，否则历史统计看似改名成功，新投稿却持续归到别处。
    incoming = PartnerAlias.query.filter(
        func.lower(PartnerAlias.alias) == name.casefold()
    ).first()
    if incoming is not None and (
        incoming.canonical.casefold() != old.casefold()
        or incoming.kind == "merge"
    ):
        raise ValueError("目标合作代理名称已被历史别名指向其他主体")
    item.name = name
    if incoming is not None:
        db.session.delete(incoming)
    PartnerAlias.query.filter_by(canonical=old).update(
        {PartnerAlias.canonical: name}, synchronize_session=False
    )
    alias = PartnerAlias.query.filter(func.lower(PartnerAlias.alias) == old.casefold()).first()
    if alias is None:
        db.session.add(PartnerAlias(alias=old, canonical=name, kind="rename"))
    # 代理档案和总览收藏也属于这个稳定实体，名称随目录一起迁移。
    from ..models import OverviewPin, PartnerProfile

    profile = db.session.get(PartnerProfile, old)
    if profile is not None:
        if db.session.get(PartnerProfile, name) is not None:
            raise ValueError("新名称已被现有的代理档案占用")
        PartnerProfile.query.filter_by(name=old).update(
            {PartnerProfile.name: name}, synchronize_session=False
        )
    OverviewPin.query.filter_by(kind="partner", name=name).delete(synchronize_session=False)
    OverviewPin.query.filter_by(kind="partner", name=old).update(
        {OverviewPin.name: name}, synchronize_session=False
    )

