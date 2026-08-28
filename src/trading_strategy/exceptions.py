"""Application-level exceptions shared without importing infrastructure layers."""


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is missing or invalid."""
