class AppError(Exception):
    """Business/domain error mapped to a JSON HTTP response."""
    status_code = 400
    code = "bad_request"

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFound(AppError):
    status_code, code = 404, "not_found"


class Forbidden(AppError):
    status_code, code = 403, "forbidden"


class Conflict(AppError):
    status_code, code = 409, "conflict"


class SlotTaken(Conflict):
    code = "slot_taken"


class InvalidTransition(Conflict):
    code = "invalid_transition"


class ValidationFailed(AppError):
    status_code, code = 422, "validation_failed"


class QuotaExceeded(Conflict):
    code = "quota_exceeded"


class IdempotencyMismatch(ValidationFailed):
    code = "idempotency_key_reused"


class ServiceUnavailable(AppError):
    status_code, code = 503, "service_unavailable"
