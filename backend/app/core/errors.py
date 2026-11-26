from __future__ import annotations


class AppError(Exception):
    """Business error rendered as {"error": {"code", "message", "details"}}."""

    status = 400

    def __init__(self, message: str, code: str = "bad_request", status: int | None = None, details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        if status is not None:
            self.status = status
        self.details = details


class NotFound(AppError):
    status = 404

    def __init__(self, message: str = "العنصر غير موجود أو لا تملك صلاحية الوصول إليه", code: str = "not_found"):
        super().__init__(message, code)


class Forbidden(AppError):
    status = 403

    def __init__(self, message: str = "لا تملك الصلاحية اللازمة لتنفيذ هذا الإجراء", code: str = "forbidden", details=None):
        super().__init__(message, code, details=details)


class Unauthorized(AppError):
    status = 401

    def __init__(self, message: str = "يلزم تسجيل الدخول", code: str = "unauthenticated"):
        super().__init__(message, code)


class Conflict(AppError):
    status = 409

    def __init__(self, message: str, code: str = "conflict", details=None):
        super().__init__(message, code, details=details)


class Validation(AppError):
    status = 422

    def __init__(self, message: str, details=None, code: str = "validation_error"):
        super().__init__(message, code, details=details)
