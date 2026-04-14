"""Custom error types for the Gmail Calendar MCP server."""

from googleapiclient.errors import HttpError


class MCPError(Exception):
    """Base error returned as a structured MCP tool error."""

    def __init__(self, message: str, code: str = "INTERNAL_ERROR"):
        super().__init__(message)
        self.code = code

    def to_dict(self) -> dict:
        return {"error": True, "code": self.code, "message": str(self)}


class AuthError(MCPError):
    def __init__(self, message: str = "Authentication required or credentials invalid."):
        super().__init__(message, "AUTH_ERROR")


class NotFoundError(MCPError):
    def __init__(self, resource: str, resource_id: str = ""):
        msg = f"{resource} not found" + (f": {resource_id}" if resource_id else "")
        super().__init__(msg, "NOT_FOUND")


class ValidationError(MCPError):
    def __init__(self, message: str):
        super().__init__(message, "VALIDATION_ERROR")


class WriteGuardError(MCPError):
    def __init__(self, message: str = "Operation blocked by write-guard policy."):
        super().__init__(message, "WRITE_GUARD")


class QuotaError(MCPError):
    def __init__(self, message: str = "Gmail API quota exceeded. Try again later."):
        super().__init__(message, "QUOTA_EXCEEDED")


def handle_http_error(e: HttpError) -> MCPError:
    """Map a Google API HttpError to an MCPError."""
    status = e.resp.status
    try:
        detail = e.error_details[0].get("message", str(e)) if e.error_details else str(e)
    except Exception:
        detail = str(e)

    if status == 401:
        return AuthError(f"Google API authentication failed: {detail}")
    if status == 403:
        if "quota" in detail.lower():
            return QuotaError(detail)
        return MCPError(f"Permission denied: {detail}", "FORBIDDEN")
    if status == 404:
        return NotFoundError("Resource", detail)
    if status == 429:
        return QuotaError(f"Rate limit exceeded: {detail}")
    return MCPError(f"Google API error {status}: {detail}", "API_ERROR")
