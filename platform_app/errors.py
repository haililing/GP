from flask import g, jsonify


class AppError(Exception):
    def __init__(self, code="VALIDATION_ERROR", message="请求参数不合法", status=400, data=None):
        self.code, self.message, self.status, self.data = code, message, status, data or {}
        super().__init__(message)


EMPTY = object()


def response(data=EMPTY, status=200, code="OK", message="success"):
    return jsonify(
        code=code,
        message=message,
        data={} if data is EMPTY else data,
        request_id=getattr(g, "request_id", "unknown"),
    ), status
