from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.finance.domain import Operation, Pair, Receipt
from backend.app.shared.infrastructure.database import get_session_factory

# A debt is closed only by a still-effective settlement.
ACTIVE_SETTLEMENT = """
    EXISTS (
        SELECT 1 FROM settlement_items AS si
        JOIN financial_operations AS s ON s.id = si.settlement_id
        WHERE si.debt_id = o.id AND s.cancelled_at IS NULL
    )
"""
PAIR_COLUMNS = "id, user_a_id, user_b_id, version"
OPERATION_COLUMNS = f"""
    o.id, o.pair_id, o.sequence_no, o.operation_type, o.creator_id,
    o.signed_amount, o.reason, o.created_at, o.cancelled_at,
    {ACTIVE_SETTLEMENT} AS settled
"""


class PostgresFinanceRepository:
    def __init__(self, db: Session):
        self.db = db

    def pair(self, pair_id: UUID, actor: UUID, *, lock: bool = False) -> Pair | None:
        locking = "FOR UPDATE" if lock else ""
        row = (
            self.db.execute(
                text(f"""
            SELECT {PAIR_COLUMNS} FROM financial_pairs
            WHERE id = :pair AND :actor IN (user_a_id, user_b_id) {locking}
        """),
                {"pair": pair_id, "actor": actor},
            )
            .mappings()
            .one_or_none()
        )
        return Pair(**row) if row is not None else None

    def create_pair(self, members: tuple[UUID, UUID]) -> Pair:
        params = {"a": members[0], "b": members[1]}
        self.db.execute(
            text("""
            INSERT INTO financial_pairs (user_a_id, user_b_id) VALUES (:a, :b)
            ON CONFLICT (user_a_id, user_b_id) DO NOTHING
        """),
            params,
        )
        row = (
            self.db.execute(
                text(f"""
            SELECT {PAIR_COLUMNS} FROM financial_pairs
            WHERE user_a_id = :a AND user_b_id = :b FOR UPDATE
        """),
                params,
            )
            .mappings()
            .one()
        )
        return Pair(**row)

    def pair_for_operation(self, operation_id: UUID, actor: UUID) -> Pair | None:
        row = (
            self.db.execute(
                text("""
            SELECT p.id, p.user_a_id, p.user_b_id, p.version FROM financial_pairs AS p
            JOIN financial_operations AS o ON o.pair_id = p.id
            WHERE o.id = :id AND :actor IN (p.user_a_id, p.user_b_id)
        """),
                {"id": operation_id, "actor": actor},
            )
            .mappings()
            .one_or_none()
        )
        return Pair(**row) if row is not None else None

    def pair_page(
        self, actor: UUID, after: UUID | None, limit: int
    ) -> list[tuple[Pair, int]]:
        rows = self.db.execute(
            text("""
            SELECT p.id, p.user_a_id, p.user_b_id, p.version,
                (SELECT COALESCE(sum(o.signed_amount), 0) FROM financial_operations AS o
                 WHERE o.pair_id = p.id AND o.cancelled_at IS NULL) AS balance
            FROM financial_pairs AS p
            WHERE :actor IN (p.user_a_id, p.user_b_id)
              AND (CAST(:after AS uuid) IS NULL OR p.id > :after)
              AND EXISTS (SELECT 1 FROM financial_operations WHERE pair_id = p.id)
            ORDER BY p.id LIMIT :limit
        """),
            {"actor": actor, "after": after, "limit": limit},
        ).mappings()
        return [
            (
                Pair(row["id"], row["user_a_id"], row["user_b_id"], row["version"]),
                int(row["balance"]),
            )
            for row in rows
        ]

    def balance(self, pair_id: UUID) -> int:
        return int(
            self.db.execute(
                text("""
            SELECT COALESCE(sum(signed_amount), 0) FROM financial_operations
            WHERE pair_id = :pair AND cancelled_at IS NULL
        """),
                {"pair": pair_id},
            ).scalar_one()
        )

    def latest_settlement(self, pair_id: UUID) -> UUID | None:
        return self.db.execute(
            text("""
            SELECT id FROM financial_operations WHERE pair_id = :pair
                AND operation_type = 'SETTLEMENT' AND cancelled_at IS NULL
            ORDER BY sequence_no DESC LIMIT 1
        """),
            {"pair": pair_id},
        ).scalar_one_or_none()

    def operation(self, pair_id: UUID, operation_id: UUID) -> Operation | None:
        row = (
            self.db.execute(
                text(f"""
            SELECT {OPERATION_COLUMNS} FROM financial_operations AS o
            WHERE o.pair_id = :pair AND o.id = :operation
        """),
                {"pair": pair_id, "operation": operation_id},
            )
            .mappings()
            .one_or_none()
        )
        return Operation(**row) if row is not None else None

    def operation_page(
        self, pair_id: UUID, before: int | None, limit: int
    ) -> list[Operation]:
        rows = self.db.execute(
            text(f"""
            SELECT {OPERATION_COLUMNS} FROM financial_operations AS o
            WHERE o.pair_id = :pair AND o.cancelled_at IS NULL
                AND (CAST(:before AS bigint) IS NULL OR o.sequence_no < :before)
            ORDER BY o.sequence_no DESC LIMIT :limit
        """),
            {"pair": pair_id, "before": before, "limit": limit},
        ).mappings()
        return [Operation(**row) for row in rows]

    def insert_operation(
        self,
        pair_id: UUID,
        sequence: int,
        actor: UUID,
        amount: int,
        operation_type: str,
        reason: str | None = None,
    ) -> UUID:
        return self.db.execute(
            text("""
            INSERT INTO financial_operations (pair_id, sequence_no, creator_id, signed_amount, operation_type, reason)
            VALUES (:pair, :sequence, :actor, :amount, :type, :reason) RETURNING id
        """),
            {
                "pair": pair_id,
                "sequence": sequence,
                "actor": actor,
                "amount": amount,
                "type": operation_type,
                "reason": reason,
            },
        ).scalar_one()

    def link_active_debts(self, pair_id: UUID, settlement_id: UUID) -> None:
        self.db.execute(
            text(f"""
            INSERT INTO settlement_items (settlement_id, debt_id)
            SELECT :settlement, o.id FROM financial_operations AS o
            WHERE o.pair_id = :pair AND o.operation_type = 'DEBT' AND o.cancelled_at IS NULL
              AND NOT {ACTIVE_SETTLEMENT}
        """),
            {"pair": pair_id, "settlement": settlement_id},
        )

    def cancel(self, operation_id: UUID, actor: UUID) -> None:
        self.db.execute(
            text("""
            UPDATE financial_operations SET cancelled_at = clock_timestamp(), cancelled_by = :actor
            WHERE id = :id
        """),
            {"id": operation_id, "actor": actor},
        )

    def save_receipt(
        self, actor: UUID, kind: str, key: UUID, request_hash: str, receipt: Receipt
    ) -> None:
        self.db.execute(
            text("UPDATE financial_pairs SET version = :version WHERE id = :pair"),
            {"pair": receipt.pair_id, "version": receipt.version},
        )
        self.db.execute(
            text("""
            INSERT INTO idempotency_keys (initiator_id, command_type, request_key, request_hash, operation_id, result_version)
            VALUES (:actor, :kind, :key, :hash, :operation, :version)
        """),
            {
                "actor": actor,
                "kind": kind,
                "key": key,
                "hash": request_hash,
                "operation": receipt.operation_id,
                "version": receipt.version,
            },
        )

    def receipt(self, actor: UUID, kind: str, key: UUID) -> tuple[str, Receipt] | None:
        # Same scope on different pairs must serialize before either transaction records a receipt.
        self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"finance:{actor}:{kind}:{key}"},
        )
        row = (
            self.db.execute(
                text("""
            SELECT k.request_hash, k.operation_id, o.pair_id, k.result_version
            FROM idempotency_keys AS k JOIN financial_operations AS o ON o.id = k.operation_id
            WHERE k.initiator_id = :actor AND k.command_type = :kind AND k.request_key = :key
        """),
                {"actor": actor, "kind": kind, "key": key},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        return row["request_hash"], Receipt(
            row["operation_id"], row["pair_id"], row["result_version"]
        )


@contextmanager
def finance_transaction(
    *, snapshot: bool = False
) -> Iterator[PostgresFinanceRepository]:
    with get_session_factory("finance").begin() as db:
        if snapshot:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            )
        yield PostgresFinanceRepository(db)


def notification_members(pair_id: UUID) -> tuple[UUID, ...]:
    with get_session_factory("finance").begin() as db:
        row = db.execute(
            text("SELECT user_a_id, user_b_id FROM financial_pairs WHERE id = :pair"),
            {"pair": pair_id},
        ).one_or_none()
        return (row.user_a_id, row.user_b_id) if row is not None else ()


def is_pair_member(pair_id: UUID, actor: UUID) -> bool:
    with finance_transaction() as repository:
        return repository.pair(pair_id, actor) is not None
