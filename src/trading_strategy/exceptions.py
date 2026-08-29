"""Application-level exceptions shared without importing infrastructure layers."""


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is missing or invalid."""


class DatabaseOperationError(RuntimeError):
    """Raised when a database operation fails without exposing connection secrets."""
