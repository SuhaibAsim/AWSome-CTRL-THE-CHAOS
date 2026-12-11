"""Domain errors mapped to HTTP status codes by the server."""


class MohallaError(Exception):
    status = 400


class ValidationError(MohallaError, ValueError):
    status = 400


class NotFound(MohallaError, LookupError):
    status = 404


class Conflict(MohallaError):
    status = 409


class IntegrationError(MohallaError):
    """An external integration (manifest store, AI parser, sender) failed."""

    status = 502
