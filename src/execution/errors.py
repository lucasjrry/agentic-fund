class ExecutionError(Exception):
    """Base error for broker configuration, scope, and vendor failures."""


class ExecutionConfigError(ExecutionError):
    """Raised when broker credentials or paper-trading settings are invalid."""


class ExecutionScopeError(ExecutionError):
    """Raised when account_id or user_id does not match the adapter."""


class ExecutionVendorError(ExecutionError):
    """Raised when the paper broker returns an unusable response."""
