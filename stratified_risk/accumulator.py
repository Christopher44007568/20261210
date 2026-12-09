"""稀疏流式累加器：整个工具的热路径与状态所有权。"""

from __future__ import annotations

import sys
from typing import Any, Iterable, Optional

from .errors import RiskDataError
from .records import (
    chain_first,
    detect_schema,
    dict_row_to_tuple,
    resolve_dict_fields,
)


class StratifiedRisk:
    """按 ``(layer, category)`` 稀疏累加事件数与暴露数的流式比较器。

    状态结构为 ``{layer: {category: [events, exposure]}}``：

    - 只创建实际出现过的层/类别组合，绝不预置默认单元；
    - 计数只做整数加法，因此分片顺序、行顺序、批次边界都不影响最终状态；
    - ``update`` 是“每次更新”入口，批量处理一个记录可迭代对象。
    """

    def __init__(
        self,
        confidence: float = 0.95,
        reference: Any = None,
        pair: Optional[tuple[Any, Any]] = None,
        correction: float = 0.5,
    ):
        self._layers: dict[Any, dict[Any, list[int]]] = {}
        self._record_count = 0
        self.confidence = float(confidence)
        self.reference = reference
        self.pair = tuple(pair) if pair is not None else None
        self.correction = float(correction)

    # ------------------------------------------------------------------ 输入

    def update(self, records: Iterable[Any], *, schema: str = "auto") -> "StratifiedRisk":
        """批量喂入记录；返回自身以便链式调用。"""
        iterator = iter(records)
        try:
            first = next(iterator)
        except StopIteration:
            return self

        if schema == "auto":
            kind = detect_schema(first)
        else:
            kind = schema

        stream = chain_first(first, iterator)
        if kind == "agg":
            self._feed_agg(stream)
        elif kind == "binary":
            self._feed_binary(stream)
        elif kind == "dict":
            self._feed_dicts(stream)
        else:
            raise RiskDataError(f"未知 schema: {schema!r}")
        return self

    def add(self, layer: Any, category: Any, events: int = 1, exposure: int = 1) -> "StratifiedRisk":
        """追加单个单元计数（便捷 API，等价于喂一条聚合记录）。"""
        self._accumulate(layer, category, events, exposure, row_hint=(layer, category))
        self._record_count += 1
        return self

    def _accumulate(self, layer, category, events, exposure, *, row_hint=None) -> None:
        if events < 0 or exposure < 0:
            raise RiskDataError(
                "计数不能为负数", layer=layer, category=category,
                value=(events, exposure),
            )
        cats = self._layers.get(layer)
        if cats is None:
            cats = {}
            self._layers[layer] = cats
        cell = cats.get(category)
        if cell is None:
            cats[category] = [events, exposure]
        else:
            cell[0] += events
            cell[1] += exposure

    def _feed_agg(self, rows: Iterable[tuple]) -> None:
        layers = self._layers
        layers_get = layers.get
        count = 0
        for row in rows:
            layer, category, events, exposure = row
            if events < 0 or exposure < 0:
                raise RiskDataError(
                    "聚合记录计数不能为负数", layer=layer, category=category,
                    value=(events, exposure),
                )
            cats = layers_get(layer)
            if cats is None:
                cats = {}
                layers[layer] = cats
                cats[category] = [events, exposure]
            else:
                cell = cats.get(category)
                if cell is None:
                    cats[category] = [events, exposure]
                else:
                    cell[0] += events
                    cell[1] += exposure
            count += 1
        self._record_count += count

    def _feed_binary(self, rows: Iterable[tuple]) -> None:
        layers = self._layers
        layers_get = layers.get
        count = 0
        for row in rows:
            layer, category, flag = row
            if flag < 0:
                raise RiskDataError(
                    "个体事件标志不能为负数", layer=layer, category=category, value=flag,
                )
            cats = layers_get(layer)
            if cats is None:
                cats = {}
                layers[layer] = cats
                cats[category] = [flag, 1]
            else:
                cell = cats.get(category)
                if cell is None:
                    cats[category] = [flag, 1]
                else:
                    cell[0] += flag
                    cell[1] += 1
            count += 1
        self._record_count += count

    def _feed_dicts(self, rows: Iterable[dict]) -> None:
        count = 0
        fields = None
        for row in rows:
            if fields is not None and all(
                key is None or key in row
                for key in (fields["layer"], fields["category"])
            ):
                try:
                    canonical = dict_row_to_tuple(row, fields)
                except RiskDataError:
                    canonical = dict_row_to_tuple(row)
            else:
                fields = resolve_dict_fields(row)
                canonical = dict_row_to_tuple(row, fields)
            if len(canonical) == 4:
                layer, category, events, exposure = canonical
                self._accumulate(layer, category, events, exposure)
            else:
                layer, category, flag = canonical
                self._accumulate(layer, category, flag, 1)
            count += 1
        self._record_count += count

    # --------------------------------------------------------------- 合并/状态

    def merge(self, other: "StratifiedRisk") -> "StratifiedRisk":
        """合并另一个累加器的计数（用于按层分片后并行/分别聚合再汇总）。"""
        for layer, categories in other._layers.items():
            target = self._layers.get(layer)
            if target is None:
                self._layers[layer] = {
                    category: [cell[0], cell[1]] for category, cell in categories.items()
                }
                continue
            for category, cell in categories.items():
                current = target.get(category)
                if current is None:
                    target[category] = [cell[0], cell[1]]
                else:
                    current[0] += cell[0]
                    current[1] += cell[1]
        self._record_count += other._record_count
        return self

    def copy(self) -> "StratifiedRisk":
        cloned = StratifiedRisk(
            confidence=self.confidence,
            reference=self.reference,
            pair=self.pair,
            correction=self.correction,
        )
        for layer, categories in self._layers.items():
            cloned._layers[layer] = {
                category: [cell[0], cell[1]] for category, cell in categories.items()
            }
        cloned._record_count = self._record_count
        return cloned

    @property
    def layer_count(self) -> int:
        return len(self._layers)

    @property
    def cell_count(self) -> int:
        return sum(len(categories) for categories in self._layers.values())

    @property
    def record_count(self) -> int:
        return self._record_count

    def counts(self) -> dict:
        """返回原始稀疏计数的深拷贝结构 ``{layer: {category: [events, exposure]}}``。"""
        return {
            layer: {category: [cell[0], cell[1]] for category, cell in categories.items()}
            for layer, categories in self._layers.items()
        }

    def state_bytes(self) -> int:
        """估算 Python 层状态占用字节数（含键对象与计数 int），用于资源闸门。"""
        total = sys.getsizeof(self._layers)
        for layer, categories in self._layers.items():
            total += sys.getsizeof(layer)
            total += sys.getsizeof(categories)
            for category, cell in categories.items():
                total += sys.getsizeof(category)
                total += sys.getsizeof(cell)
                total += sys.getsizeof(cell[0]) + sys.getsizeof(cell[1])
        return total

    # ------------------------------------------------------------------ 结果

    def result(self, confidence: Optional[float] = None, reference: Any = None,
              pair: Optional[tuple[Any, Any]] = None) -> dict:
        """计算完整分层风险报告（每次调用都从整数计数重新计算，幂等）。"""
        from .report import build_report

        return build_report(
            self,
            confidence=self.confidence if confidence is None else float(confidence),
            reference=self.reference if reference is None else reference,
            pair=self.pair if pair is None else (tuple(pair) if pair else None),
        )

    def to_json(self, indent: Optional[int] = 2, **json_kwargs) -> str:
        import json

        payload = self.result()
        json_kwargs.setdefault("ensure_ascii", False)
        json_kwargs.setdefault("allow_nan", False)
        return json.dumps(payload, indent=indent, **json_kwargs)
