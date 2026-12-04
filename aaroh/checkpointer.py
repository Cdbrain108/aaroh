"""Durable SQLite checkpointer implementing LangGraph BaseCheckpointSaver."""
from __future__ import annotations

import random
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    DeltaChannelHistory,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
)


class SqliteCheckpointSaver(BaseCheckpointSaver[str]):
    """SQLite-backed LangGraph checkpointer isolated in lg_* tables."""

    def __init__(
        self,
        db_path: str = ":memory:",
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._shared_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._shared_conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._shared_conn is not None:
            return self._shared_conn
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _close_if_owned(self, conn: sqlite3.Connection) -> None:
        if self._shared_conn is None:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS lg_checkpoints (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL DEFAULT '',
                        checkpoint_id TEXT NOT NULL,
                        parent_checkpoint_id TEXT,
                        checkpoint_type TEXT NOT NULL,
                        checkpoint_blob BLOB NOT NULL,
                        metadata_type TEXT NOT NULL,
                        metadata_blob BLOB NOT NULL,
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                    );
                    CREATE TABLE IF NOT EXISTS lg_blobs (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL DEFAULT '',
                        channel TEXT NOT NULL,
                        version TEXT NOT NULL,
                        value_type TEXT NOT NULL,
                        value_blob BLOB NOT NULL,
                        PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
                    );
                    CREATE TABLE IF NOT EXISTS lg_writes (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL DEFAULT '',
                        checkpoint_id TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        idx INTEGER NOT NULL,
                        channel TEXT NOT NULL,
                        value_type TEXT NOT NULL,
                        value_blob BLOB NOT NULL,
                        task_path TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                    );
                    """
                )
                conn.commit()
            finally:
                self._close_if_owned(conn)

    def close(self) -> None:
        with self._lock:
            if self._shared_conn is not None:
                self._shared_conn.close()
                self._shared_conn = None

    def _load_blobs(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for channel, version in versions.items():
            row = conn.execute(
                """
                SELECT value_type, value_blob FROM lg_blobs
                WHERE thread_id = ? AND checkpoint_ns = ? AND channel = ? AND version = ?
                """,
                (thread_id, checkpoint_ns, channel, str(version)),
            ).fetchone()
            if row is None or row[0] == "empty":
                continue
            result[channel] = self.serde.loads_typed((row[0], row[1]))
        return result

    def _load_writes(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, Any]]:
        rows = conn.execute(
            """
            SELECT task_id, channel, value_type, value_blob FROM lg_writes
            WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
            ORDER BY task_id, idx
            """,
            (thread_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
        return [(tid, ch, self.serde.loads_typed((vt, vb))) for tid, ch, vt, vb in rows]

    def _build_tuple(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
        parent_id: str | None,
        cp_type: str,
        cp_blob: bytes,
        meta_type: str,
        meta_blob: bytes,
    ) -> CheckpointTuple:
        cp = self.serde.loads_typed((cp_type, cp_blob))
        metadata = self.serde.loads_typed((meta_type, meta_blob))
        writes = self._load_writes(conn, thread_id, checkpoint_ns, checkpoint_id)
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint={
                **cp,
                "channel_values": self._load_blobs(
                    conn, thread_id, checkpoint_ns, cp.get("channel_versions", {})
                ),
            },
            metadata=metadata,
            pending_writes=writes,
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": parent_id,
                    }
                }
                if parent_id
                else None
            ),
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        with self._lock:
            conn = self._connect()
            try:
                if checkpoint_id:
                    row = conn.execute(
                        """
                        SELECT checkpoint_id, parent_checkpoint_id, checkpoint_type, checkpoint_blob,
                               metadata_type, metadata_blob
                        FROM lg_checkpoints
                        WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                        """,
                        (thread_id, checkpoint_ns, checkpoint_id),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT checkpoint_id, parent_checkpoint_id, checkpoint_type, checkpoint_blob,
                               metadata_type, metadata_blob
                        FROM lg_checkpoints
                        WHERE thread_id = ? AND checkpoint_ns = ?
                        ORDER BY checkpoint_id DESC LIMIT 1
                        """,
                        (thread_id, checkpoint_ns),
                    ).fetchone()
                if not row:
                    return None
                return self._build_tuple(conn, thread_id, checkpoint_ns, *row)
            finally:
                self._close_if_owned(conn)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        results: list[CheckpointTuple] = []
        with self._lock:
            conn = self._connect()
            try:
                sql = """
                    SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                           checkpoint_type, checkpoint_blob, metadata_type, metadata_blob
                    FROM lg_checkpoints WHERE 1=1
                """
                params: list[Any] = []
                if config:
                    sql += " AND thread_id = ?"
                    params.append(config["configurable"]["thread_id"])
                    if "checkpoint_ns" in config["configurable"]:
                        sql += " AND checkpoint_ns = ?"
                        params.append(config["configurable"]["checkpoint_ns"])
                    cp_id = get_checkpoint_id(config)
                    if cp_id:
                        sql += " AND checkpoint_id = ?"
                        params.append(cp_id)
                if before and (before_id := get_checkpoint_id(before)):
                    sql += " AND checkpoint_id < ?"
                    params.append(before_id)
                sql += " ORDER BY checkpoint_id DESC"
                rows = conn.execute(sql, params).fetchall()
                for row in rows:
                    tid, ns, cp_id, parent_id, cp_t, cp_b, m_t, m_b = row
                    metadata = self.serde.loads_typed((m_t, m_b))
                    if filter and not all(metadata.get(k) == v for k, v in filter.items()):
                        continue
                    results.append(self._build_tuple(conn, tid, ns, cp_id, parent_id, cp_t, cp_b, m_t, m_b))
                    if limit is not None and len(results) >= limit:
                        break
            finally:
                self._close_if_owned(conn)
        return iter(results)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        cp = checkpoint.copy()
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        values: dict[str, Any] = cp.pop("channel_values")  # type: ignore[misc]
        cp_type, cp_blob = self.serde.dumps_typed(cp)
        meta_type, meta_blob = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        parent_id = config["configurable"].get("checkpoint_id")

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for channel, version in new_versions.items():
                    if channel in values:
                        vt, vb = self.serde.dumps_typed(values[channel])
                    else:
                        vt, vb = ("empty", b"")
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO lg_blobs
                        (thread_id, checkpoint_ns, channel, version, value_type, value_blob)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (thread_id, checkpoint_ns, channel, str(version), vt, vb),
                    )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO lg_checkpoints
                    (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                     checkpoint_type, checkpoint_blob, metadata_type, metadata_blob)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (thread_id, checkpoint_ns, checkpoint["id"], parent_id, cp_type, cp_blob, meta_type, meta_blob),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                self._close_if_owned(conn)

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for idx, (channel, val) in enumerate(writes):
                    mapped_idx = WRITES_IDX_MAP.get(channel, idx)
                    vt, vb = self.serde.dumps_typed(val)
                    if mapped_idx >= 0:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO lg_writes
                            (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, value_type, value_blob, task_path)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (thread_id, checkpoint_ns, checkpoint_id, task_id, mapped_idx, channel, vt, vb, task_path),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO lg_writes
                            (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, value_type, value_blob, task_path)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (thread_id, checkpoint_ns, checkpoint_id, task_id, mapped_idx, channel, vt, vb, task_path),
                        )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                self._close_if_owned(conn)

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for tbl in ("lg_checkpoints", "lg_blobs", "lg_writes"):
                    conn.execute(f"DELETE FROM {tbl} WHERE thread_id = ?", (thread_id,))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                self._close_if_owned(conn)

    def get_delta_channel_history(
        self, *, config: RunnableConfig, channels: Sequence[str]
    ) -> Mapping[str, DeltaChannelHistory]:
        if not channels:
            return {}
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"].get("checkpoint_id", "")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT parent_checkpoint_id FROM lg_checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
                    (thread_id, checkpoint_ns, checkpoint_id),
                ).fetchone()
                chain: list[str] = []
                current = row[0] if row else None
                while current:
                    chain.append(current)
                    prow = conn.execute(
                        "SELECT parent_checkpoint_id FROM lg_checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
                        (thread_id, checkpoint_ns, current),
                    ).fetchone()
                    current = prow[0] if prow else None

                collected: dict[str, list[tuple[str, str, Any]]] = {c: [] for c in channels}
                seeds: dict[str, Any] = {}
                remaining = set(channels)
                for cp_id in chain:
                    if not remaining:
                        break
                    c_row = conn.execute(
                        "SELECT checkpoint_type, checkpoint_blob FROM lg_checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
                        (thread_id, checkpoint_ns, cp_id),
                    ).fetchone()
                    terminated: set[str] = set()
                    if c_row:
                        ckpt = self.serde.loads_typed((c_row[0], c_row[1]))
                        versions = ckpt.get("channel_versions", {})
                        for ch in remaining:
                            ver = versions.get(ch)
                            if ver is None:
                                continue
                            b_row = conn.execute(
                                "SELECT value_type, value_blob FROM lg_blobs WHERE thread_id=? AND checkpoint_ns=? AND channel=? AND version=?",
                                (thread_id, checkpoint_ns, ch, str(ver)),
                            ).fetchone()
                            if b_row and b_row[0] != "empty":
                                seeds[ch] = self.serde.loads_typed((b_row[0], b_row[1]))
                                terminated.add(ch)
                    w_rows = conn.execute(
                        """
                        SELECT task_id, channel, value_type, value_blob FROM lg_writes
                        WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?
                        ORDER BY task_id DESC, idx DESC
                        """,
                        (thread_id, checkpoint_ns, cp_id),
                    ).fetchall()
                    for tid, ch, vt, vb in w_rows:
                        if ch in remaining:
                            collected[ch].append((tid, ch, self.serde.loads_typed((vt, vb))))
                    remaining -= terminated

                out: dict[str, DeltaChannelHistory] = {}
                for ch in channels:
                    entry: DeltaChannelHistory = {"writes": list(reversed(collected[ch]))}
                    if ch in seeds:
                        entry["seed"] = seeds[ch]
                    out[ch] = entry
                return out
            finally:
                self._close_if_owned(conn)

    async def aget_delta_channel_history(
        self, *, config: RunnableConfig, channels: Sequence[str]
    ) -> Mapping[str, DeltaChannelHistory]:
        return self.get_delta_channel_history(config=config, channels=channels)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)

    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        return f"{current_v + 1:032}.{random.random():016}"
