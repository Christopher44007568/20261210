"""风险与区间的纯函数实现。

主区间是对数风险比（log RR）的 Wald 区间；当 2x2 表出现零格导致原始公式
未定义时，使用 Haldane-Anscombe 修正（四个格子各加 0.5）。修正等价于
“为区间宽度多保留一些计数”，区间只会更宽、更保守，不会越出 RR 的合法域
 ``(0, +∞)``。每个组的风险另给 Wilson 得分区间，零事件时自然退化为
 ``[0, z²/(n+z²)]``，单样本时也落在 ``[0, 1]`` 内。
"""

from __future__ import annotations

import math
from typing import Optional

_Z_CACHE: dict[float, float] = {}


def confidence_z(level: float = 0.95) -> float:
    """返回双侧置信水平 ``level`` 对应的标准正态分位数（如 0.95 -> 1.959964）。"""
    cached = _Z_CACHE.get(level)
    if cached is not None:
        return cached
    if not 0.5 < level < 1.0:
        raise ValueError(f"confidence level must be in (0.5, 1), got {level!r}")
    target = 0.5 + 0.5 * level
    low, high = 0.0, 8.0
    for _ in range(70):
        mid = (low + high) * 0.5
        cdf = 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0)))
        if cdf < target:
            low = mid
        else:
            high = mid
    z = (low + high) * 0.5
    _Z_CACHE[level] = z
    return z


def wilson_interval(events, exposure, z: float) -> tuple[float, float]:
    """单组二项风险的 Wilson 95%（或指定 z）得分区间，结果裁剪到 ``[0, 1]``。"""
    if exposure is None or exposure <= 0:
        return 0.0, 1.0
    p = min(1.0, max(0.0, events / exposure))
    z2 = z * z
    denom = 1.0 + z2 / exposure
    center = (p + z2 / (2.0 * exposure)) / denom
    margin = (
        z
        * math.sqrt(max(p * (1.0 - p) / exposure + z2 / (4.0 * exposure * exposure), 0.0))
        / denom
    )
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return float(low), float(high)


def risk_point(events, exposure) -> Optional[float]:
    if exposure is None or exposure <= 0:
        return None
    return events / exposure


def risk_ratio_point(et, nt, ec, nc):
    """真实计数下的风险比点估计。

    返回 ``(rr, kind)``：
    ``finite`` 普通正值；``zero`` 分子臂零事件（RR=0）；
    ``infinite`` 分母臂零事件而分子臂有事件（RR=+∞，报告中用 None 表示）；
    ``both_zero`` 两臂均零事件（0/0 未定义）；
    ``no_exposure`` 某臂暴露为 0，风险不可定义。
    """
    if nt is None or nc is None or nt <= 0 or nc <= 0:
        return None, "no_exposure"
    if ec == 0 and et == 0:
        return None, "both_zero"
    if ec == 0:
        return math.inf, "infinite"
    if et == 0:
        return 0.0, "zero"
    return (et / nt) / (ec / nc), "finite"


def risk_direction(rr_kind: str, rr, pt, pc) -> tuple[str, Optional[int]]:
    """根据点估计给出稳定的风险方向（相对分子臂）。"""
    if rr_kind == "finite":
        if rr > 1.0 + 1e-12:
            return "higher", 1
        if rr < 1.0 - 1e-12:
            return "lower", -1
        return "equal", 0
    if rr_kind == "zero":
        return "lower", -1
    if rr_kind == "infinite":
        return "higher", 1
    if rr_kind == "both_zero":
        return "equal", 0
    if pt is not None and pc is not None:
        if pt > pc + 1e-15:
            return "higher", 1
        if pt < pc - 1e-15:
            return "lower", -1
        return "equal", 0
    return "indeterminate", None


def comparison_status(et, nt, ec, nc) -> str:
    """比较的显式状态，优先级：单样本 > 零暴露 > 零事件 > 正常。"""
    if nt is None or nc is None:
        return "missing_cell"
    if nt + nc <= 1:
        return "single_sample"
    if nt <= 0 or nc <= 0:
        return "zero_exposure"
    if et == 0 or ec == 0:
        return "zero_event"
    return "ok"


def comparison_stats(et, nt, ec, nc, level: float = 0.95, correction: float = 0.5) -> dict:
    """计算一个层内两臂比较的全部统计量。

    输入为四个非负计数（分子/治疗臂 ``et, nt`` 与分母/对照臂 ``ec, nc``）。
    输出全部 JSON 安全：无限 RR 以 ``None`` 表示，区间端点均为有限浮点数。
    """
    z = confidence_z(level)
    pt = risk_point(et, nt)
    pc = risk_point(ec, nc)
    rr, rr_kind = risk_ratio_point(et, nt, ec, nc)
    direction, sign = risk_direction(rr_kind, rr, pt, pc)
    status = comparison_status(et, nt, ec, nc)

    zero_event_sides = [
        name
        for name, value in (("numerator", et), ("denominator", ec))
        if value == 0
    ]
    zero_exposure_sides = [
        name
        for name, value in (("numerator", nt), ("denominator", nc))
        if value is not None and value <= 0
    ]
    single_sample = (nt is not None and nc is not None and nt + nc <= 1)

    raw_defined = (
        et is not None and ec is not None and nt is not None and nc is not None
        and et > 0 and ec > 0 and nt > 0 and nc > 0
    )

    if raw_defined:
        log_rr = math.log(rr)
        var_log_rr = 1.0 / et - 1.0 / nt + 1.0 / ec - 1.0 / nc
        se_log_rr = math.sqrt(max(var_log_rr, 0.0))
        rr_low = math.exp(log_rr - z * se_log_rr)
        rr_high = math.exp(log_rr + z * se_log_rr)
        method = "log_rr_wald"
        corrected = False

        rd = pt - pc
        var_rd = pt * (1.0 - pt) / nt + pc * (1.0 - pc) / nc
        se_rd = math.sqrt(max(var_rd, 0.0))
        rd_low = rd - z * se_rd
        rd_high = rd + z * se_rd
        rd_method = "risk_difference_wald"
    else:
        # Haldane-Anscombe：2x2 四个格子各加 correction（默认 0.5）。
        c = correction
        et2 = et + c
        nt2 = nt + 2.0 * c
        ec2 = ec + c
        nc2 = nc + 2.0 * c
        pt2 = et2 / nt2
        pc2 = ec2 / nc2
        rr2 = pt2 / pc2
        log_rr2 = math.log(rr2)
        var_log_rr = 1.0 / et2 - 1.0 / nt2 + 1.0 / ec2 - 1.0 / nc2
        se_log_rr = math.sqrt(max(var_log_rr, 0.0))
        rr_low = math.exp(log_rr2 - z * se_log_rr)
        rr_high = math.exp(log_rr2 + z * se_log_rr)
        method = f"log_rr_wald_haldane_anscombe_{c:g}"
        corrected = True

        rd = (pt - pc) if (pt is not None and pc is not None) else None
        rd_center = pt2 - pc2
        var_rd = pt2 * (1.0 - pt2) / nt2 + pc2 * (1.0 - pc2) / nc2
        se_rd = math.sqrt(max(var_rd, 0.0))
        rd_low = rd_center - z * se_rd
        rd_high = rd_center + z * se_rd
        rd_method = f"risk_difference_wald_ha_{c:g}"

    return {
        "risk_numerator": pt,
        "risk_denominator": pc,
        "risk_ratio": (None if rr_kind in ("infinite", "both_zero", "no_exposure") else rr),
        "risk_ratio_kind": rr_kind,
        "risk_ratio_infinite": rr_kind == "infinite",
        "risk_difference": rd,
        "direction": direction,
        "direction_sign": sign,
        "ci_level": level,
        "ci_method": method,
        "interval_corrected": corrected,
        "ci_low": float(rr_low),
        "ci_high": float(rr_high),
        "rr_ci_low": float(rr_low),
        "rr_ci_high": float(rr_high),
        "rd_ci_low": float(rd_low),
        "rd_ci_high": float(rd_high),
        "rd_ci_method": rd_method,
        "status": status,
        "zero_event_sides": zero_event_sides,
        "zero_exposure_sides": zero_exposure_sides,
        "single_sample": bool(single_sample),
    }
