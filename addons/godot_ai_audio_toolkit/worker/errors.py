"""Errors returned to the editor by the audio worker."""


class ErrorCode:
    VALUE_OUT_OF_RANGE = "VALUE_OUT_OF_RANGE"
    INVALID_PARAMS = "INVALID_PARAMS"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AudioError(ValueError):
    def __init__(self, code: str, message: str, data: dict | None = None):
        super().__init__(message)
        self.code = code
        self.data = data or {}
