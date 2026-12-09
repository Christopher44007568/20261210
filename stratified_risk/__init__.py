"""分层风险比较工具（stratified risk comparison）。

面向“事件表按层拆散、分片乱序送入”的评估场景：

- 稀疏维护实际出现的 ``(layer, category)`` 单元，不预置默认计数；
- 所有计数只做整数可加聚合，任意分片边界与乱序都与整表一次计算一致；
- 每层两个类别给出事件/暴露计数、风险、风险方向和风险比（RR）置信区间；
- 零事件列、单样本层、零暴露单元给出显式状态与保守区间；负计数直接报错。

典型用法::

    from stratified_risk import StratifiedRisk

    tool = StratifiedRisk()
    tool.update([("L1", "treatment", 80, 100), ("L1", "control", 40, 100)])
    report = tool.result()

记录格式见 :mod:`stratified_risk.records` 与 README“输入契约”。
"""

from .accumulator import StratifiedRisk
from .errors import RiskDataError
from .report import build_report
from .stats import (
    comparison_stats,
    confidence_z,
    risk_ratio_point,
    wilson_interval,
)

__version__ = "1.0.0"

# 语义别名，方便不同评估脚本按自己的命名习惯导入。
StratifiedRiskComparator = StratifiedRisk
RiskComparator = StratifiedRisk
StreamingRiskTable = StratifiedRisk


def analyze_table(records, confidence: float = 0.95, reference=None, pair=None):
    """一次性整表计算的便捷入口，返回与流式 ``result()`` 完全同构的报告。"""
    tool = StratifiedRisk(confidence=confidence, reference=reference, pair=pair)
    tool.update(records)
    return tool.result()


__all__ = [
    "StratifiedRisk",
    "StratifiedRiskComparator",
    "RiskComparator",
    "StreamingRiskTable",
    "RiskDataError",
    "build_report",
    "analyze_table",
    "comparison_stats",
    "confidence_z",
    "risk_ratio_point",
    "wilson_interval",
    "__version__",
]
