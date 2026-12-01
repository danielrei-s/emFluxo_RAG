"""Tabelas locais: pastas autorizadas, estado dos documentos e consentimento (F11-T03)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from rag_core.errors import NotFound, ValidationFailed

from rag_local.classification import suggest_classification
from rag_local.consent import Action, State, transition
from rag_local.exclusions import exclusion_reason

NewFilePolicy = Literal["ask", "auto_types", "never"]
SCHEMA = """
create table if not exists workspaces (
  id text primary key, root_path text not null unique, display_name text not null,
  new_file_policy text not null default 'ask'
    check (new_file_policy in ('ask','auto_types','never')),
  auto_types text not null default '[]', created_at text not null);
create table if not exists local_documents (
  doc_id text primary key, workspace_id text not null references workspaces(id) on delete cascade,
  rel_path text not null, size integer not null, mtime real not null, file_hash text,
  ext text not null, suggested_classification text not null, classification text not null,
  state text not null, local_only integer not null default 1, error_code text,
  updated_at text not null, unique (workspace_id, rel_path));
create table if not exists local_jobs (
  id integer primary key autoincrement,
  kind text not null check (kind in ('index','delete','rescan')),
  doc_id text, rel_path text, created_at text not null, attempts integer not null default 0);
create table if not exists transparency_log (
  answer_id text primary key, ts text not null, destination text not null,
  excerpts_json text not null, redactions integer not null);
create table if not exists consent_events (
  id integer primary key autoincrement, ts text not null, workspace_id text not null,
  doc_id text, action text not null, actor text not null);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class LocalRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        conn.execute("pragma foreign_keys = on")  # o SQLite não aplica o cascade sem isto
        conn.executescript(SCHEMA)
        conn.commit()

    # -------------------------------------------------------------- pastas
    def add_workspace(
        self,
        root_path: str,
        display_name: str,
        policy: NewFilePolicy = "ask",
        auto_types: list[str] | None = None,
    ) -> str:
        workspace_id = uuid.uuid4().hex
        try:
            self._conn.execute(
                "insert into workspaces (id, root_path, display_name, new_file_policy, auto_types, "
                "created_at) values (?, ?, ?, ?, ?, ?)",
                (
                    workspace_id,
                    root_path,
                    display_name,
                    policy,
                    json.dumps(auto_types or []),
                    _now(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationFailed(subcode="workspace_exists") from exc
        self._event(workspace_id, None, "workspace_add", "user")
        self._conn.commit()
        return workspace_id

    def workspaces(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "select id, root_path, display_name, new_file_policy, auto_types from workspaces "
            "order by display_name"
        ).fetchall()
        return [
            {"id": r[0], "root_path": r[1], "display_name": r[2], "new_file_policy": r[3],
             "auto_types": json.loads(r[4])}
            for r in rows
        ]  # fmt: skip

    def remove_workspace(self, workspace_id: str) -> None:
        self._event(workspace_id, None, "workspace_remove", "user")
        self._conn.execute("delete from workspaces where id = ?", (workspace_id,))
        self._conn.commit()

    # ---------------------------------------------------------- documentos
    def propose(
        self, workspace_id: str, rel_path: str, size: int, mtime: float, ext: str
    ) -> str | None:
        """Regista um ficheiro como ``pending``; devolve ``None`` se estiver excluído."""
        if exclusion_reason(rel_path) is not None:
            return None
        doc_id = uuid.uuid4().hex
        suggested = suggest_classification(rel_path)
        try:
            self._conn.execute(
                "insert into local_documents (doc_id, workspace_id, rel_path, size, mtime, ext, "
                "suggested_classification, classification, state, updated_at) "
                "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc_id, workspace_id, rel_path, size, mtime, ext.lower(), suggested, suggested,
                 State.PENDING, _now()),
            )  # fmt: skip
        except sqlite3.IntegrityError as exc:
            raise ValidationFailed(subcode="document_exists") from exc
        self._conn.commit()
        return doc_id

    def document(self, doc_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "select workspace_id, rel_path, size, mtime, state, classification, file_hash, "
            "local_only, ext from local_documents where doc_id = ?",
            (doc_id,),
        ).fetchone()
        if row is None:
            raise NotFound()
        return {"workspace_id": row[0], "rel_path": row[1], "size": row[2], "mtime": row[3],
                "state": row[4], "classification": row[5], "file_hash": row[6],
                "local_only": bool(row[7]), "ext": row[8]}  # fmt: skip

    def state(self, doc_id: str) -> State:
        row = self._conn.execute(
            "select state from local_documents where doc_id = ?", (doc_id,)
        ).fetchone()
        if row is None:
            raise NotFound()
        return State(row[0])

    def apply(self, doc_id: str, action: Action, actor: str = "user") -> State:
        """Aplica uma transição e grava o evento de consentimento (INV-10)."""
        row = self._conn.execute(
            "select workspace_id, state from local_documents where doc_id = ?", (doc_id,)
        ).fetchone()
        if row is None:
            raise NotFound()
        new_state = transition(State(row[1]), action)  # ConsentError se não for permitido
        self._conn.execute(
            "update local_documents set state = ?, updated_at = ? where doc_id = ?",
            (new_state, _now(), doc_id),
        )
        self._event(row[0], doc_id, str(action), actor)
        self._conn.commit()
        return new_state

    def set_classification(self, doc_id: str, classification: str) -> None:
        if classification not in {"public", "internal", "confidential", "restricted"}:
            raise ValidationFailed(subcode="invalid_classification")
        self._conn.execute(
            "update local_documents set classification = ?, updated_at = ? where doc_id = ?",
            (classification, _now(), doc_id),
        )
        self._conn.commit()

    def documents(self, workspace_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "select doc_id, rel_path, state, classification, suggested_classification, local_only "
            "from local_documents where workspace_id = ? order by rel_path",
            (workspace_id,),
        ).fetchall()
        return [
            {"doc_id": r[0], "rel_path": r[1], "state": r[2], "classification": r[3],
             "suggested_classification": r[4], "local_only": bool(r[5])}
            for r in rows
        ]  # fmt: skip

    def set_local_only(self, doc_id: str, local_only: bool) -> None:
        self._conn.execute(
            "update local_documents set local_only = ?, updated_at = ? where doc_id = ?",
            (int(local_only), _now(), doc_id),
        )
        self._conn.commit()

    def update_workspace(
        self, workspace_id: str, policy: NewFilePolicy, auto_types: list[str]
    ) -> None:
        cursor = self._conn.execute(
            "update workspaces set new_file_policy = ?, auto_types = ? where id = ?",
            (policy, json.dumps(auto_types), workspace_id),
        )
        if cursor.rowcount == 0:
            raise NotFound()
        self._event(workspace_id, None, "workspace_policy", "user")
        self._conn.commit()

    def enqueue_job(self, kind: str, doc_id: str | None = None, rel_path: str | None = None) -> int:
        cursor = self._conn.execute(
            "insert into local_jobs (kind, doc_id, rel_path, created_at) values (?, ?, ?, ?)",
            (kind, doc_id, rel_path, _now()),
        )
        self._conn.commit()
        return int(cursor.lastrowid or 0)

    def jobs(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "select id, kind, doc_id, rel_path, attempts from local_jobs order by id"
        ).fetchall()
        return [
            {"id": r[0], "kind": r[1], "doc_id": r[2], "rel_path": r[3], "attempts": r[4]}
            for r in rows
        ]

    def update_file_info(self, doc_id: str, size: int, mtime: float, file_hash: str | None) -> None:
        self._conn.execute(
            "update local_documents set size = ?, mtime = ?, file_hash = ?, error_code = null, "
            "updated_at = ? where doc_id = ?",
            (size, mtime, file_hash, _now(), doc_id),
        )
        self._conn.commit()

    def set_error(self, doc_id: str, code: str) -> None:
        self._conn.execute(
            "update local_documents set error_code = ?, updated_at = ? where doc_id = ?",
            (code, _now(), doc_id),
        )
        self._conn.commit()

    def delete_document_row(self, doc_id: str) -> None:
        self._conn.execute("delete from local_documents where doc_id = ?", (doc_id,))
        self._conn.commit()

    def has_job(self, kind: str, doc_id: str) -> bool:
        row = self._conn.execute(
            "select 1 from local_jobs where kind = ? and doc_id = ?", (kind, doc_id)
        ).fetchone()
        return row is not None

    def next_job(self) -> dict[str, Any] | None:
        row = self._conn.execute(
            "select id, kind, doc_id, rel_path, attempts from local_jobs order by id limit 1"
        ).fetchone()
        if row is None:
            return None
        self._conn.execute("update local_jobs set attempts = attempts + 1 where id = ?", (row[0],))
        self._conn.commit()
        return {"id": row[0], "kind": row[1], "doc_id": row[2], "rel_path": row[3],
                "attempts": row[4] + 1}  # fmt: skip

    def finish_job(self, job_id: int) -> None:
        self._conn.execute("delete from local_jobs where id = ?", (job_id,))
        self._conn.commit()

    def drop_jobs(self, doc_id: str) -> None:
        self._conn.execute("delete from local_jobs where doc_id = ?", (doc_id,))
        self._conn.commit()

    # --------------------------------------------------------- transparência
    def log_transparency(
        self, answer_id: str, destination: str, excerpts: list[dict[str, Any]], redactions: int
    ) -> None:
        self._conn.execute(
            "insert into transparency_log (answer_id, ts, destination, excerpts_json, redactions) "
            "values (?, ?, ?, ?, ?)",
            (answer_id, _now(), destination, json.dumps(excerpts), redactions),
        )
        self._conn.commit()

    def transparency(self, answer_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "select ts, destination, excerpts_json, redactions from transparency_log "
            "where answer_id = ?",
            (answer_id,),
        ).fetchone()
        if row is None:
            raise NotFound()
        return {"answer_id": answer_id, "ts": row[0], "destination": row[1],
                "excerpts": json.loads(row[2]), "redactions": row[3]}  # fmt: skip

    # ------------------------------------------------------------- eventos
    def _event(self, workspace_id: str, doc_id: str | None, action: str, actor: str) -> None:
        self._conn.execute(
            "insert into consent_events (ts, workspace_id, doc_id, action, actor) "
            "values (?, ?, ?, ?, ?)",
            (_now(), workspace_id, doc_id, action, actor),
        )

    def events(self, doc_id: str | None = None) -> list[dict[str, Any]]:
        if doc_id is None:
            rows = self._conn.execute(
                "select ts, workspace_id, doc_id, action, actor from consent_events order by id"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "select ts, workspace_id, doc_id, action, actor from consent_events "
                "where doc_id = ? order by id",
                (doc_id,),
            ).fetchall()
        return [
            {"ts": r[0], "workspace_id": r[1], "doc_id": r[2], "action": r[3], "actor": r[4]}
            for r in rows
        ]
