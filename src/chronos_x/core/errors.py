from typing import Any


class ApiError(Exception):
    """Rendered as the stable error envelope {code, message, field_errors, retryable, trace_id}."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        field_errors: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.retryable, self.field_errors, self.headers = retryable, field_errors or {}, headers

    def body(self, trace_id: str) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message,
                          "field_errors": self.field_errors, "retryable": self.retryable,
                          "trace_id": trace_id}}  # fmt: skip


def not_found(kind: str = "resource") -> ApiError:
    # Same response for "does not exist" and "belongs to another tenant" (non-enumerating).
    return ApiError(404, "not_found", f"{kind} not found")
