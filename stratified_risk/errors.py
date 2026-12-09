"""本工具的显式错误类型。"""


class RiskDataError(ValueError):
    """输入计数不合法（例如负计数、无法识别的记录形态）。

    评估对“负计数”要求明确结果：流式更新遇到此类记录时立即抛出本异常，
    异常消息携带层、类别与原始值，调用方可以捕获并给出明确的失败结论，
    而不是把负数静默当成 0 或产生 NaN。
    """

    def __init__(self, message: str, *, layer=None, category=None, value=None):
        super().__init__(message)
        self.layer = layer
        self.category = category
        self.value = value

    def to_dict(self) -> dict:
        return {
            "error": "RiskDataError",
            "message": str(self),
            "layer": self.layer,
            "category": self.category,
            "value": self.value,
        }
