"""Decode pgoutput and acknowledge commits only after durable application writes."""
import hashlib
import json
import logging
import os
import struct
import time
from contextlib import closing
from datetime import UTC, datetime

import psycopg2
from psycopg2.extras import LogicalReplicationConnection
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from datadna.db import changes, make_engine
from datadna.workflow import enqueue, record

SLOT = "datadna_slot"
PUBLICATION = "datadna_changes"
logger = logging.getLogger("datadna")


class Decoder:
    def __init__(self):
        self.relations = {}
        self.pending = []

    @staticmethod
    def cstring(data, offset):
        end = data.index(0, offset)
        return data[offset:end].decode(), end + 1

    def tuple_data(self, data, offset, columns):
        count = struct.unpack_from("!H", data, offset)[0]
        offset += 2
        if count != len(columns):
            raise ValueError("Unexpected pgoutput tuple shape")
        values = {}
        for name, oid in columns:
            marker = data[offset:offset + 1]
            offset += 1
            if marker in (b"n", b"u"):
                continue
            if marker != b"t":
                raise ValueError(f"Unsupported pgoutput field {marker!r}")
            size = struct.unpack_from("!I", data, offset)[0]
            offset += 4
            value = data[offset:offset + size].decode()
            offset += size
            values[name] = json.loads(value) if oid in (114, 3802) else value
        return values, offset

    def feed(self, data):
        tag = data[:1]
        if tag == b"B":
            self.pending = []
        elif tag == b"R":
            relation = struct.unpack_from("!I", data, 1)[0]
            schema, offset = self.cstring(data, 5)
            table, offset = self.cstring(data, offset)
            count = struct.unpack_from("!H", data, offset + 1)[0]
            offset += 3
            columns = []
            for _ in range(count):
                name, offset = self.cstring(data, offset + 1)
                oid = struct.unpack_from("!I", data, offset)[0]
                offset += 8
                columns.append((name, oid))
            self.relations[relation] = (schema, table, columns)
        elif tag in (b"I", b"U", b"D"):
            relation = struct.unpack_from("!I", data, 1)[0]
            schema, table, columns = self.relations[relation]
            if (schema, table) != ("public", "sandbox_changes"):
                raise ValueError(f"Unexpected publication table {schema}.{table}")
            offset, old, new = 5, None, None
            if data[offset:offset + 1] in (b"K", b"O"):
                old, offset = self.tuple_data(data, offset + 1, columns)
            if data[offset:offset + 1] == b"N":
                new, _ = self.tuple_data(data, offset + 1, columns)
            if tag == b"U":
                new = {**(old or {}), **(new or {})}
            row = new if new is not None else old
            if not row:
                raise ValueError("WAL operation is missing its row image")
            self.pending.append(("INSERT" if tag == b"I" else "UPDATE" if tag == b"U" else "DELETE",
                                 row, old, new))
        elif tag == b"C":
            _, end_lsn, micros = struct.unpack_from("!QQq", data, 2)
            pending, self.pending = self.pending, []
            committed_at = datetime.fromtimestamp(946684800 + micros / 1_000_000, UTC)
            return end_lsn, committed_at, pending
        return None


def persist(engine, end_lsn, committed_at, messages):
    position = f"{end_lsn >> 32:X}/{end_lsn & 0xffffffff:X}"
    with engine.begin() as connection:
        batches = {}
        pending = []
        for ordinal, (operation, row, old, new) in enumerate(messages):
            sid = row["simulation_id"]
            key = hashlib.sha256(f"{position}/{ordinal}".encode()).hexdigest()[:40]
            pending.append(dict(id=key, simulation_id=sid, operation=operation, position=position,
                                payload={"transport": "pgoutput", "before": old, "after": new,
                                         "change_id": row["change_id"], "committed_at": committed_at.isoformat()}))
        if not pending:
            return
        statement = insert(changes).on_conflict_do_nothing(index_elements=["id"]).returning(
            changes.c.simulation_id, changes.c.operation)
        for start in range(0, len(pending), 500):
            for sid, operation in connection.execute(statement, pending[start:start + 500]):
                tally = batches.setdefault(sid, {})
                tally[operation] = tally.get(operation, 0) + 1
        for sid, operations in batches.items():
            record(connection, "wal_changes_captured", sid, position=position, operations=operations,
                   capture_ms=round((datetime.now(UTC) - committed_at).total_seconds() * 1000, 2))
            if "INSERT" in operations:
                enqueue(connection, "propagate0", sid, idempotent=True)


def create_slot(engine):
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(912830)"))
        if not connection.scalar(text("SELECT 1 FROM pg_replication_slots WHERE slot_name=:slot"), {"slot": SLOT}):
            connection.execute(text("SELECT pg_create_logical_replication_slot(:slot, 'pgoutput')"), {"slot": SLOT})


def consume(engine):
    create_slot(engine)
    dsn = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with closing(psycopg2.connect(dsn, connection_factory=LogicalReplicationConnection)) as replication:
        decoder = Decoder()
        with replication.cursor() as cursor:
            cursor.start_replication(slot_name=SLOT, options={"proto_version": "1", "publication_names": PUBLICATION, "messages": "true"},
                                     decode=False, status_interval=5)

            def receive(message):
                result = decoder.feed(message.payload)
                if result is not None:
                    end_lsn, committed_at, messages = result
                    persist(engine, end_lsn, committed_at, messages)
                    message.cursor.send_feedback(flush_lsn=end_lsn, force=True)

            cursor.consume_stream(receive)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    engine = make_engine()
    while True:
        try:
            consume(engine)
        except (psycopg2.OperationalError, OSError):
            logger.exception("CDC disconnected. Retrying from the durable replication slot.")
            time.sleep(float(os.getenv("CDC_RECONNECT_SECONDS", "3")))
