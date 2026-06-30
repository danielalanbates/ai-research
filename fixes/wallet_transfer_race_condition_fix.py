"""
Fix for Issue #92: Race Condition in Wallet Transfer

ROOT CAUSE
----------
A naive wallet transfer reads the sender's balance, checks it in Python,
then writes back the new balance. Two concurrent transfers can both read
the same starting balance, both pass the check, and both write — letting
the sender spend the same funds twice (TOCTOU / lost-update).

Additional issues commonly seen:
  * Sender and receiver updated in separate transactions (partial transfer
    on crash).
  * Locks acquired in arbitrary order across transfers (deadlock risk).
  * No validation of positive amount / self-transfer.

FIX
---
1. Run the entire transfer inside a single database transaction.
2. Acquire row-level locks with SELECT ... FOR UPDATE so concurrent
   transfers serialize on the affected rows.
3. Always lock accounts in a deterministic order (sorted by id) to
   prevent deadlocks between A->B and B->A transfers.
4. Re-read the balance *after* locking, then check sufficiency.
5. Validate amount > 0 and sender != receiver before doing any work.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class InsufficientFunds(Exception):
    """Raised when the sender does not have enough balance."""


class InvalidTransfer(Exception):
    """Raised for malformed transfer requests (non-positive amount, self-transfer)."""


class DBConnection(Protocol):
    def cursor(self): ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...


def transfer(
    conn: DBConnection,
    sender_id: int,
    receiver_id: int,
    amount: Decimal,
) -> None:
    """Atomically move ``amount`` from sender to receiver.

    Safe under concurrent calls: row-level locks serialize transfers that
    touch the same accounts, and the deterministic lock order prevents
    deadlocks between A->B and B->A.
    """
    if amount is None or Decimal(amount) <= 0:
        raise InvalidTransfer("amount must be positive")
    if sender_id == receiver_id:
        raise InvalidTransfer("sender and receiver must differ")

    # Deterministic lock order — sort by id so A->B and B->A acquire
    # locks in the same order and cannot deadlock.
    first, second = sorted((sender_id, receiver_id))

    cur = conn.cursor()
    try:
        # Single transaction; SELECT ... FOR UPDATE blocks concurrent
        # writers until we commit.
        cur.execute(
            "SELECT id, balance FROM accounts WHERE id IN (%s, %s) FOR UPDATE",
            (first, second),
        )
        rows = {row[0]: row[1] for row in cur.fetchall()}
        if sender_id not in rows or receiver_id not in rows:
            raise InvalidTransfer("unknown account")

        sender_balance = Decimal(rows[sender_id])
        if sender_balance < Decimal(amount):
            raise InsufficientFunds(
                f"account {sender_id} balance {sender_balance} < {amount}"
            )

        # Atomic balance updates inside the same transaction. Using
        # ``balance = balance - %s`` (rather than writing back a value
        # we computed in Python) is defense-in-depth against any future
        # code path that forgets the lock.
        cur.execute(
            "UPDATE accounts SET balance = balance - %s WHERE id = %s",
            (amount, sender_id),
        )
        cur.execute(
            "UPDATE accounts SET balance = balance + %s WHERE id = %s",
            (amount, receiver_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ---------------------------------------------------------------------------
# Reference: the BUGGY version this fix replaces (kept for documentation).
# ---------------------------------------------------------------------------
#
# def transfer_buggy(conn, sender_id, receiver_id, amount):
#     cur = conn.cursor()
#     cur.execute("SELECT balance FROM accounts WHERE id=%s", (sender_id,))
#     balance = cur.fetchone()[0]                  # <-- race: read
#     if balance < amount:
#         raise InsufficientFunds()
#     new_balance = balance - amount               # <-- race: compute
#     cur.execute("UPDATE accounts SET balance=%s WHERE id=%s",
#                 (new_balance, sender_id))       # <-- race: write
#     cur.execute("UPDATE accounts SET balance=balance+%s WHERE id=%s",
#                 (amount, receiver_id))
#     conn.commit()
#
# Two concurrent calls can both read ``balance``, both pass the check,
# and both write ``balance - amount``, causing the sender to spend the
# same funds twice while the receiver is credited twice.
