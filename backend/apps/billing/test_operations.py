from .operations import NAMESPACE, operation_lock_key

KEY_VECTOR = -454689056054950020


def test_operation_key_is_a_fixed_signed_64_bit_number():
    # A fixed vector: the key must be the same in every server process, so it can
    # never come from Python's per-process hash().
    key = operation_lock_key(7, "6f1c0d52-3a4b-4c5d-8e9f-0a1b2c3d4e5f")
    assert key == operation_lock_key(7, "6f1c0d52-3a4b-4c5d-8e9f-0a1b2c3d4e5f")
    assert -(2**63) <= key < 2**63
    assert key == KEY_VECTOR
    assert NAMESPACE == "dwella:payment-operation:"


def test_operation_key_differs_by_workspace_and_operation():
    op = "6f1c0d52-3a4b-4c5d-8e9f-0a1b2c3d4e5f"
    assert operation_lock_key(7, op) != operation_lock_key(8, op)
    assert operation_lock_key(7, op) != operation_lock_key(7, op.replace("6f", "7f", 1))
