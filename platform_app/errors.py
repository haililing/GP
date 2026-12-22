# errors.py　平台统一错误类型和 HTTP 响应封装。
# 前端可从统一结构读取错误原因。

from flask import g, jsonify


class AppError(Exception):
    def __init__(self, code="VALIDATION_ERROR", message="请求参数不合法", status=400, data=None):
        self.code, self.message, self.status, self.data = code, message, status, data or {}
        super().__init__(message)


EMPTY = object()


# 缺少数据与显式返回空值要分开处理，避免客户端误判请求结果。
def response(data=EMPTY, status=200, code="OK", message="success"):
    return jsonify(
        code=code,
        message=message,
        data={} if data is EMPTY else data,
        request_id=getattr(g, "request_id", "unknown"),
    ), status
