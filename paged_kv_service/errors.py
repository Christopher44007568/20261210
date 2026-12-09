from __future__ import annotations


class PagedKVError(RuntimeError):
    """Base class for paged KV service failures."""


class InvalidTokenError(PagedKVError):
    """A token id is outside the configured vocabulary."""


class UnknownRequestError(PagedKVError):
    """The requested request id does not exist."""


class RequestNotActiveError(PagedKVError):
    """A batch step was requested for a finished or released request."""


class PageIntegrityError(PagedKVError):
    """A page mapping, reference count or generation invariant is violated."""
