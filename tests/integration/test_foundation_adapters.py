import hashlib
import sqlite3
import unittest
from datetime import UTC, datetime
from tempfile import TemporaryDirectory

from toeflex_foundation.diagnostics import FoundationVectorError
from toeflex_foundation.jobs import InMemoryJobTransport, JobRequest, JobState
from toeflex_foundation.object_store import FilesystemObjectStore
from toeflex_foundation.outbox import OutboxEvent, SQLiteOutbox
from toeflex_foundation.vector import InMemoryVectorIndex, VectorRecord


class FoundationAdapterTests(unittest.TestCase):
    def test_filesystem_object_put_is_checksum_preserving_and_idempotent(self) -> None:
        with TemporaryDirectory() as temp:
            store = FilesystemObjectStore(temp)
            data = b"fixture artifact"
            digest = hashlib.sha256(data).hexdigest()
            first = store.put(
                "runs/r1/artifact.bin",
                data,
                expected_sha256=digest,
                metadata={"kind": "test"},
            )
            second = store.put(
                "runs/r1/artifact.bin",
                data,
                expected_sha256=digest,
                metadata={"kind": "test"},
            )
            self.assertEqual(first, second)
            self.assertEqual(store.get(first.key), data)

    def test_vector_rebuild_copies_authoritative_records_and_requires_private_scope(self) -> None:
        source = [VectorRecord("a", [1.0, 0.0], "v1", "institution:A")]
        index = InMemoryVectorIndex()
        index.rebuild(source)
        source.append(VectorRecord("b", [0.0, 1.0], "v1", "public"))
        self.assertEqual([record.record_id for record in index.records()], ["a"])
        with self.assertRaises(FoundationVectorError):
            index.search([1.0, 0.0], content_scope=None)
        self.assertEqual(
            index.search([1.0, 0.0], content_scope="institution:A")[0].record.record_id,
            "a",
        )
        index.drop()
        self.assertEqual(len(index), 0)

    def test_job_duplicate_submission_and_result_are_idempotent(self) -> None:
        jobs = InMemoryJobTransport()
        request = JobRequest("job-1", "idem-1", {"task": "fixture"}, "trace-1")
        first = jobs.enqueue(request)
        duplicate = jobs.enqueue(JobRequest("job-1", "idem-1", {"task": "fixture"}, "trace-1"))
        self.assertEqual(first, duplicate)
        leased = jobs.claim("worker-1")
        assert leased is not None
        completed = jobs.complete(leased.job_id, {"status": "ok"})
        self.assertEqual(completed.state, JobState.SUCCEEDED)
        self.assertEqual(jobs.complete(leased.job_id, {"status": "ok"}), completed)

    def test_sqlite_outbox_targets_shared_table_and_is_idempotent(self) -> None:
        connection = sqlite3.connect(":memory:")
        outbox = SQLiteOutbox(connection)
        event = OutboxEvent.create(
            event_id="event-1",
            topic="vector.rebuild",
            payload={"record_id": "a"},
            trace_id="trace-1",
            idempotency_key="idem-1",
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        self.assertEqual(outbox.append(event), event)
        self.assertEqual(outbox.append(event), event)
        self.assertEqual(len(outbox.unpublished()), 1)
        published = outbox.mark_published("event-1", datetime(2026, 1, 2, tzinfo=UTC))
        self.assertIsNotNone(published.published_at)
        self.assertEqual(outbox.unpublished(), ())
        columns = {row[1] for row in connection.execute("PRAGMA table_info(projection_outbox)")}
        self.assertEqual(
            columns,
            {
                "event_id",
                "topic",
                "payload_json",
                "trace_id",
                "idempotency_key",
                "occurred_at",
                "published_at",
            },
        )


if __name__ == "__main__":
    unittest.main()
