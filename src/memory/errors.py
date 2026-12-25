class StoreError(Exception):
    """Base error for scoped persistence and ledger invariants."""


class FundNotFoundError(StoreError):
    """Raised when a fund_id is not present in the store."""


class ScopeError(StoreError):
    """Raised when fund_id or owner_id does not match the stored fund."""


class LedgerError(StoreError):
    """Raised when an append would violate cash, position, or append-only rules."""
