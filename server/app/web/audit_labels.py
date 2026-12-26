import re

# 角色名 → 人能读的说法。审计详情会原样显示在 /audit 页面，
# 写 role=admin 等于把库字段名搬给了业务用户。
ROLE_LABELS = {"admin": "管理员", "viewer": "只读"}


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role or "", role or "未知")


# 旧审计记录的 detail 是 `username=admin role=admin` 这种库字段名风格。
# 库里的历史数据不改（那是事实记录，而且回写历史审计本身就不该干），
# 在渲染层统一换算成现在的新说法，让同一张表只有一种风格。
_LEGACY_LOGIN_DETAIL = re.compile(r"^\s*username=(\S+)\s+role=(\S+)\s*$")


def normalize_detail(detail: str | None) -> str | None:
    """把历史审计的字段名风格转成业务用语；认不出来就原文返回。

    只处理确定能识别的格式，绝不猜测：
      username=admin role=admin  →  账号 admin · 角色 管理员
    角色查不到时回落原始字串（如 role=auditor → 角色 auditor），
    不显示 None、不吞掉信息。
    """
    if not detail:
        return detail
    m = _LEGACY_LOGIN_DETAIL.match(detail)
    if not m:
        return detail
    username, role = m.group(1), m.group(2)
    return f"账号 {username} · 角色 {role_label(role)}"
