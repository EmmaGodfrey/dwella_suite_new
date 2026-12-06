"""Request-local actor attribution without retaining users between requests."""

from contextlib import contextmanager
from contextvars import ContextVar

_request = ContextVar("operational_notice_request", default=None)


def current_actor():
    request = _request.get()
    user = getattr(request, "user", None)
    return user if user and user.is_authenticated else None


class NoticeActorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # DRF attaches its authenticated user to this Django request before views
        # write records. Retain the request, rather than an early AnonymousUser.
        token = _request.set(request)
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)


_quiet_billing = ContextVar("quiet_billing_notices", default=False)


@contextmanager
def quiet_billing_notices():
    """Inside this block, newly created invoices and payments queue no notices.

    For records of money already received outside Dwella (catch-up history): the
    tenant was not billed or paid just now, so no invoice or receipt is sent to anyone.
    Corrections and reversals made later still notify as usual.
    """
    token = _quiet_billing.set(True)
    try:
        yield
    finally:
        _quiet_billing.reset(token)


def billing_notices_quiet():
    return _quiet_billing.get()
