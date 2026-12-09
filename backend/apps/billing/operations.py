"""One reservation per money operation id, shared by every writer that accepts one.

Record payment, Record several months and the month checklist all store
`Payment(organization, operation_id)`. Two requests with the same id must not both
write, even when they touch different leases (so no row lock would make them meet).
Each writer calls `reserve_payment_operation` first, before looking for an earlier
attempt: the second waits here for the first to commit, then sees its payments.

The key is a stable signed 64-bit number (never Python's `hash()`, which differs
between processes), in its own namespace. Nothing else takes these keys, so this lock
adds no cycle with the lease, invoice and organization locks taken after it.
"""

import hashlib

from django.db import connection

NAMESPACE = "dwella:payment-operation:"


def operation_lock_key(organization_id, operation_id):
    digest = hashlib.sha256(f"{NAMESPACE}{organization_id}:{operation_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def reserve_payment_operation(organization_id, operation_id):
    """Hold the operation's reservation until the surrounding transaction ends."""
    if connection.vendor != "postgresql":
        # SQLite (tests, local) runs one writer at a time already.
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)",
            [operation_lock_key(organization_id, operation_id)],
        )
