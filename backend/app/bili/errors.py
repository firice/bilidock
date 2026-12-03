from __future__ import annotations


class BiliError(Exception):
    def __init__(self, message: str, *, code: int = -1, status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


class RiskControlError(BiliError):
    def __init__(self, message: str = "触发 B 站风控，请稍后重试或登录后再试"):
        super().__init__(message, code=-352, status=429)


class LoginRequiredError(BiliError):
    def __init__(self, message: str = "该内容需要登录 B 站账号后访问"):
        super().__init__(message, code=-101, status=401)


class NotFoundError(BiliError):
    def __init__(self, message: str = "内容不存在或已被删除", code: int = -404):
        super().__init__(message, code=code, status=404)


class UpstreamError(BiliError):
    def __init__(self, message: str, code: int = -1):
        super().__init__(message, code=code, status=502)
