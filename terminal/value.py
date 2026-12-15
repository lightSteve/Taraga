"""재무제표와 주가로 저평가 정도를 계산한다. Quant 프로젝트의 점수 규칙을 옮겼고, 외부 호출은 하지 않는다."""

import math
from collections import defaultdict
from collections.abc import Iterable
from statistics import median
from typing import Any

Row = dict[str, Any]

REQUIRED_RETURN = 0.08
MIN_PEERS = 5
MAX_SCORE = 5.0
WEIGHTS = {"per": 1.5, "pbr": 1.5, "margin": 1.0, "health": 1.0}
LABELS = {"per": "PER", "pbr": "PBR", "margin": "이익률", "health": "재무건전성"}
PER_STEPS = ((0.50, 1.5), (0.75, 1.0), (1.00, 0.5), (1.25, 0.25))  # 업종 중앙값 대비 배수 → 점수
PBR_STEPS = ((0.50, 1.5), (0.75, 1.0), (1.00, 0.5))
MARGIN_STEPS = ((0.15, 1.0), (0.10, 0.75), (0.05, 0.5), (0.0, 0.25))
DEBT_STEPS = ((0.5, 0.5), (1.0, 0.35), (2.0, 0.15))
CURRENT_STEPS = ((2.0, 0.5), (1.5, 0.35), (1.0, 0.15))
GRADES = ((4.5, "A+"), (4.0, "A"), (3.0, "B"), (2.0, "C"), (1.0, "D"))


def divide(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b is not None and b > 0 else None


def metrics(raw: Row, price: float | None, shares: float) -> Row:
    """raw는 최근 4개 분기 합계와 최근 분기 말 잔액. shares는 우선주를 포함한 전체 상장주식수."""
    eps, bps = divide(raw["income"], shares), divide(raw["equity"], shares)
    return {
        "eps": eps, "bps": bps,
        "per": divide(price, eps), "pbr": divide(price, bps),  # 적자나 자본잠식이면 None
        "roe": divide(raw["income"], raw["equity"]), "margin": divide(raw["income"], raw["revenue"]),
        "debt": divide(raw["liabilities"], raw["total_equity"]), "current": divide(raw["current_assets"], raw["current_liabilities"]),
        "loss": raw["income"] is not None and raw["income"] <= 0, "as_of": raw["as_of"],
    }


def peer_medians(rows: Iterable[tuple[str, Row]]) -> dict[str, Row]:
    """업종별 PER·PBR 중앙값. 비교할 종목이 적은 업종은 전체 중앙값을 쓴다. 빈 문자열 키가 전체다."""
    groups: dict[str, list[Row]] = defaultdict(list)
    for sector, m in rows:
        groups[sector].append(m)
        groups[""].append(m)
    everything = {k: _median(m[k] for m in groups[""]) for k in ("per", "pbr")}
    out: dict[str, Row] = {}
    for sector, members in groups.items():
        own = {k: _median((m[k] for m in members), MIN_PEERS) for k in ("per", "pbr")}
        out[sector] = {k: own[k] or everything[k] for k in own} | {"own": sector != "" and all(own.values())}
    return out or {"": {"per": None, "pbr": None, "own": False}}


def _median(values: Iterable[float | None], least: int = 1) -> float | None:
    found = [v for v in values if v]
    return median(found) if len(found) >= least else None


def _below(value: float, steps: Iterable[tuple[float, float]]) -> float:
    return next((points for limit, points in steps if value < limit), 0.0)


def _above(value: float, steps: Iterable[tuple[float, float]]) -> float:
    return next((points for limit, points in steps if value >= limit), 0.0)


def score(m: Row, peers: Row) -> Row | None:
    """0~5점. 은행처럼 해당 없는 항목은 빼고 남은 만점 기준으로 환산한다."""
    parts: dict[str, float | None] = dict.fromkeys(WEIGHTS)
    if m["loss"]:
        parts["per"] = 0.0
    elif m["per"] and peers["per"]:
        parts["per"] = _below(m["per"] / peers["per"], PER_STEPS)
    if m["pbr"] and peers["pbr"]:
        parts["pbr"] = _below(m["pbr"] / peers["pbr"], PBR_STEPS)
    if m["margin"] is not None:
        parts["margin"] = 0.0 if m["loss"] else _above(m["margin"], MARGIN_STEPS)
    if m["debt"] is not None and m["current"] is not None:
        parts["health"] = round(_below(m["debt"], DEBT_STEPS) + _above(m["current"], CURRENT_STEPS), 2)
    if parts["per"] is None or parts["pbr"] is None:
        return None
    known = {k: v for k, v in parts.items() if v is not None}
    total = round(sum(known.values()) / sum(WEIGHTS[k] for k in known) * MAX_SCORE, 1)
    return {"total": total, "parts": parts, "grade": next((g for limit, g in GRADES if total >= limit), "F")}


def fair_values(m: Row, peers: Row, price: float | None) -> Row | None:
    """세 가지 방식의 추정 가격과 그 가운데 값. 적자이거나 현재가를 모르면 계산하지 않는다."""
    if not price or not m["eps"] or m["eps"] <= 0 or not m["bps"]:
        return None
    models = {"roe": m["bps"] * m["roe"] / REQUIRED_RETURN, "graham": math.sqrt(22.5 * m["eps"] * m["bps"])}
    if peers["per"]:
        models["peer"] = m["eps"] * peers["per"]
    middle = median(models.values())
    return {"models": models, "mid": middle, "gap": middle / price - 1}


def evaluate(m: Row, peers: Row, price: float | None) -> Row:
    return {**m, "score": score(m, peers), "fair": fair_values(m, peers, price), "peers": peers}
