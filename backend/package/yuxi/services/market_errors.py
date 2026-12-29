"""市场用例的稳定错误类型。"""


class MarketError(Exception):
    """带稳定错误码和 HTTP 语义的市场用例错误。"""

    def __init__(self, code: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
