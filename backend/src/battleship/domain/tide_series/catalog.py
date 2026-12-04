"""潮汐连战限制目录（协议稳定 id）。"""

from __future__ import annotations

from typing import Any

RESTRICTION_IDS: tuple[str, ...] = (
    "reduced_draw",
    "commander_lock",
    "no_malfunction",
    "shallow_chain",
    "no_ship_return",
    "opening_reveal",
)

RESTRICTION_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "reduced_draw",
        "name": "减员补给",
        "summary": "双方各自准备阶段抽牌数 -1，最低为 0；其他时点抽牌不受影响。",
    },
    {
        "id": "commander_lock",
        "name": "将令搁置",
        "summary": "本局不能发动指挥官主动技能；被动仍生效，已选指挥官仍可展示。",
    },
    {
        "id": "no_malfunction",
        "name": "失灵禁令",
        "summary": "组建共享牌堆时移除全部「失灵！」；本局无法获得或使用该卡。",
    },
    {
        "id": "shallow_chain",
        "name": "浅层连锁",
        "summary": "一条连锁最多 2 环；试图追加第 3 环不合法、不能入链。",
    },
    {
        "id": "no_ship_return",
        "name": "停航回港",
        "summary": "把已击沉舰移回战场的效果可发动，但回场结算无效，已付代价不退。",
    },
    {
        "id": "opening_reveal",
        "name": "开局暴露",
        "summary": "布船完成后猜拳前，双方同时各随机公开一艘仍隐藏的己舰。",
    },
)

_BY_ID = {row["id"]: row for row in RESTRICTION_CATALOG}


def restriction_by_id(restriction_id: str | None) -> dict[str, str] | None:
    if not restriction_id:
        return None
    row = _BY_ID.get(str(restriction_id))
    return dict(row) if row else None


def available_restrictions() -> list[dict[str, str]]:
    return [dict(row) for row in RESTRICTION_CATALOG]


def is_known_restriction(restriction_id: Any) -> bool:
    return isinstance(restriction_id, str) and restriction_id in _BY_ID


__all__ = [
    "RESTRICTION_CATALOG",
    "RESTRICTION_IDS",
    "available_restrictions",
    "is_known_restriction",
    "restriction_by_id",
]
