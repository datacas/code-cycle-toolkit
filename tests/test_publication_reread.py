"""#446: a review or rereview publication is confirmed by a bounded re-read.

The runtime never posts. After a `review` or `rereview` stage the change
request is read again, with backoff, before a publication that was not seen is
called absent, and a read failure is never read as an absence.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any, TypeVar

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import cycle_history as ch  # noqa: E402
import cycle_journal  # noqa: E402
import run_cycle as rc  # noqa: E402
import telemetry as tm  # noqa: E402
import test_cycle_history as th  # noqa: E402
from test_run_cycle import APPROVED, RunCycleTestCase, Scripted, block  # noqa: E402

REPO, REQUEST = th.REPO, th.REQUEST
T = TypeVar("T")


def required(value: T | None) -> T:
    assert value is not None
    return value


def attempt_in(task: str) -> str:
    return required(re.search(r"Runtime attempt_id: ([^. ]+)\.", task)).group(1)


def publication(store: ch.CycleHistoryStore, attempt: str) -> dict[str, Any]:
    return required(store.publication(attempt))


def check_of(store: ch.CycleHistoryStore, attempt: str) -> dict[str, Any]:
    return required(store.publication_check(attempt))


class StoreTests(th.StoreTestCase):
    def expect(self, attempt: str, stage: str = "review", **kw) -> None:
        self.store.expect_publication(attempt, REPO, REQUEST, stage, **kw)

    def settle(self, attempt: str, state: str, rereads: int = 3, error=None,
               stage: str = "review") -> None:
        self.store.settle_publication(attempt, REPO, REQUEST, stage, state, rereads, error)

    def state(self, attempt: str) -> str:
        return publication(self.store, attempt)["state"]

    def test_states_distinguish_a_confirmed_absence_from_a_read_failure(self) -> None:
        self.expect("attempt-a")
        self.expect("attempt-b")

        self.settle("attempt-a", "failed")
        self.settle("attempt-b", "verification_error", error="gh exited 1")

        self.assertEqual("failed", self.state("attempt-a"))
        self.assertEqual("verification_error", self.state("attempt-b"))
        check = check_of(self.store, "attempt-b")
        self.assertEqual((3, "gh exited 1"), (check["rereads"], check["last_error"]))
        self.assertEqual([], self.store.pending_publications(REPO, REQUEST))
        self.assertEqual(["attempt-b"], [item["attempt_id"] for item in
                                         self.store.unverified_publications(REPO, REQUEST, "review")])

    def test_the_provider_error_is_redacted_and_bounded(self) -> None:
        self.expect("attempt-a")

        self.settle("attempt-a", "verification_error",
                    error="HTTP 502 Authorization: Bearer abc123secret " + "x" * 500)

        stored = check_of(self.store, "attempt-a")["last_error"]
        self.assertNotIn("abc123secret", stored)
        self.assertLessEqual(len(stored), 201)

    def test_a_failed_attempt_is_retried_once_and_the_claim_is_exclusive(self) -> None:
        self.expect("attempt-a")
        self.settle("attempt-a", "failed")

        first = self.store.claim_retries(REPO, REQUEST, "review")
        second = self.store.claim_retries(REPO, REQUEST, "review")

        self.assertEqual((["attempt-a"], []), (first, second))
        self.expect("attempt-b", retry_of=first)
        self.assertEqual("attempt-b", check_of(self.store, "attempt-a")["retried_by"])
        self.assertEqual("attempt-a", check_of(self.store, "attempt-b")["retry_of"])

    def test_a_retry_is_never_retried_again(self) -> None:
        self.expect("attempt-a")
        self.settle("attempt-a", "failed")
        self.expect("attempt-b", retry_of=self.store.claim_retries(REPO, REQUEST, "review"))

        self.settle("attempt-b", "failed")

        self.assertEqual([], self.store.claim_retries(REPO, REQUEST, "review"))

    def test_a_published_attempt_is_never_moved_back(self) -> None:
        remote = th.FakeRemote(th.CLAIMED)
        self.sync(remote)
        self.expect("attempt-a")
        remote.items.append(th.comment(30, None, extra=th._receipt("attempt-a", "review")))
        self.sync(remote)

        self.settle("attempt-a", "failed")

        self.assertEqual("published", self.state("attempt-a"))
        self.assertEqual([], self.store.claim_retries(REPO, REQUEST, "review"))

    def test_a_later_publication_supersedes_a_failed_attempt(self) -> None:
        remote = th.FakeRemote(th.CLAIMED)
        self.sync(remote)
        self.expect("attempt-a")
        self.settle("attempt-a", "failed")
        self.expect("attempt-b")
        remote.items.append(th.comment(30, None, extra=th._receipt("attempt-b", "review")))

        self.sync(remote)

        self.assertEqual("superseded", self.state("attempt-a"))
        self.assertEqual("published", self.state("attempt-b"))

    def test_an_unknown_settled_state_is_refused(self) -> None:
        self.expect("attempt-a")
        with self.assertRaises(ch.HistoryError):
            self.settle("attempt-a", "lost")


class SchemaCompatibilityTests(unittest.TestCase):
    OLD_TABLE = (
        "CREATE TABLE cycle_publications ("
        "attempt_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, change_request_id TEXT NOT NULL, "
        "stage TEXT NOT NULL CHECK(stage IN ('implement', 'review', 'resolve', 'rereview')), "
        "state TEXT NOT NULL CHECK(state IN ('pending', 'published', 'superseded')), "
        "comment_id TEXT, head_sha TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "schema_version INTEGER NOT NULL)")

    def test_an_older_outbox_is_migrated_without_losing_a_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "t.sqlite"
            connection = sqlite3.connect(path)
            connection.execute(self.OLD_TABLE)
            connection.execute("CREATE INDEX cycle_publications_pending ON cycle_publications "
                               "(repo_id, change_request_id, stage, state)")
            connection.execute(
                "INSERT INTO cycle_publications VALUES ('old-1', ?, ?, 'review', 'pending', "
                "NULL, NULL, 't', 't', 1)", (REPO, REQUEST))
            connection.execute(
                "INSERT INTO cycle_publications VALUES ('old-2', ?, ?, 'resolve', 'published', "
                "'9', ?, 't', 't', 1)", (REPO, REQUEST, "b" * 40))
            connection.commit()
            connection.close()

            tm.Telemetry(path)
            tm.Telemetry(path)  # a second open leaves the migrated table alone
            store = ch.CycleHistoryStore(path)

            self.assertEqual(["old-1"], [item["attempt_id"] for item in
                                         store.pending_publications(REPO, REQUEST)])
            old = publication(store, "old-2")
            self.assertEqual(("published", "9"), (old["state"], old["comment_id"]))
            store.settle_publication("old-1", REPO, REQUEST, "review", "failed", 3)
            self.assertEqual("failed", publication(store, "old-1")["state"])
            # Close before the directory is removed: Windows cannot delete an open file.
            with contextlib.closing(sqlite3.connect(path)) as connection:
                indexes = [row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='cycle_publications'")]
            self.assertIn("cycle_publications_pending", indexes)

    def test_an_outbox_reader_of_the_earlier_states_still_works(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "t.sqlite"
            tm.Telemetry(path)
            store = ch.CycleHistoryStore(path)
            store.expect_publication("attempt-a", REPO, REQUEST, "review")

            # The earlier reader: rows of ten columns, `pending` only.
            self.assertEqual(["attempt-a"], [item["attempt_id"] for item in
                                             store.pending_publications(REPO, REQUEST, "review")])
            with contextlib.closing(sqlite3.connect(path)) as connection:
                row = connection.execute("SELECT * FROM cycle_publications").fetchone()
            self.assertEqual(10, len(row))
            self.assertEqual(29, tm.SCHEMA_VERSION)


class DelayedRemote(th.FakeRemote):
    """A change request whose published comment appears after some reads."""

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.hidden: list = []
        self.reads = 0
        self.reveal_after = 0
        self.fail_after: int | None = None

    def hide(self, item, *, until: int) -> None:
        """`item` is posted now but seen only from read `until` + 1."""
        self.hidden.append(item)
        self.reads, self.reveal_after = 0, until

    def probe(self, repo_id, change_request_id):
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            raise rc.CycleDriverError("gh exited 1: HTTP 502")
        if self.hidden and self.reads > self.reveal_after:
            self.items.extend(self.hidden)
            self.hidden = []
        return super().probe(repo_id, change_request_id)

    def receipts(self, attempt: str) -> int:
        return sum(attempt in item.body for item in self.items) + sum(
            attempt in item.body for item in self.hidden)


class Publisher(Scripted):
    """A reviewer that publishes, the way a stage does, or does not."""

    def __init__(self, remote: DelayedRemote, stage: str, publish) -> None:
        super().__init__("claude")
        self.remote, self.stage, self.publish = remote, stage, publish
        self.prompts: list[str] = []

    def spoken(self, task: str) -> str:
        self.prompts.append(task)
        self.publish(self.remote, self.stage, attempt_in(task), task)
        return super().spoken(task)


def post(number: int, *, until: int = 0):
    def publish(remote: DelayedRemote, stage: str, attempt: str, _task: str) -> None:
        item = th.comment(number, None, extra=th._receipt(attempt, stage))
        if until:
            remote.hide(item, until=until)
        else:
            remote.items.append(item)
    return publish


def silent(_remote, _stage, _attempt, _task) -> None:
    """A stage whose publication is never seen."""


def unreadable_after_posting(remote: DelayedRemote, stage: str, attempt: str, task: str) -> None:
    """A stage that publishes, after which the host stops answering reads."""
    post(30, until=99)(remote, stage, attempt, task)
    remote.fail_after = 0


def unreadable_without_posting(remote: DelayedRemote, _stage, _attempt, _task) -> None:
    remote.fail_after = 0


class _RereadCases(RunCycleTestCase):
    """Cases shared by `review` and `rereview`; `stage` names the one under test."""

    stage = ""

    def drive(self, remote: DelayedRemote, publish):
        self.sleeps: list[float] = []
        self.reviewer = Publisher(remote, self.stage, publish)
        return self.run_cycle(
            Scripted("codex"), self.reviewer, start_from=self.stage,
            change_request_id=REQUEST, history_remote=remote,
            trusted_authors=("reviewer",), publication_sleep=self.sleeps.append)

    def history(self) -> ch.CycleHistoryStore:
        return ch.CycleHistoryStore(self.store.path)

    def attempt(self) -> str:
        return attempt_in(self.reviewer.prompts[-1])

    def warnings(self, report) -> list[str]:
        return [w for detail in report.stage_details for w in detail.warnings
                if "publication" in w]

    def events(self):
        return [row for row in cycle_journal.events(self.store.path, REPO)
                if row.get("component") == "publication_reread"]

    def test_a_delayed_publication_is_confirmed_by_a_reread(self) -> None:
        remote = DelayedRemote(th.CLAIMED)

        report = self.drive(remote, post(30, until=2))

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.warnings(report))
        self.assertEqual([1.0, 2.0], self.sleeps)
        attempt = self.attempt()
        self.assertEqual("published", publication(self.history(), attempt)["state"])
        self.assertEqual(2, check_of(self.history(), attempt)["rereads"])
        (event,) = self.events()
        self.assertEqual("confirmed", event["status"])
        self.assertEqual(1, len(self.reviewer.prompts))

    def test_a_publication_seen_at_once_needs_no_wait(self) -> None:
        remote = DelayedRemote(th.CLAIMED)

        report = self.drive(remote, post(30))

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([], self.sleeps)
        self.assertEqual(0, check_of(self.history(), self.attempt())["rereads"])

    def test_an_absent_publication_is_failed_after_three_rereads(self) -> None:
        remote = DelayedRemote(th.CLAIMED)

        report = self.drive(remote, silent)

        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual([1.0, 2.0, 4.0], self.sleeps)
        attempt = self.attempt()
        self.assertEqual("failed", publication(self.history(), attempt)["state"])
        self.assertEqual(3, check_of(self.history(), attempt)["rereads"])
        self.assertTrue([w for w in self.warnings(report) if attempt in w and "marked failed" in w])
        (event,) = self.events()
        self.assertEqual("not_observed", event["status"])

    def test_the_retry_reuses_a_late_comment_and_never_duplicates_it(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        # The comment exists on the host but stays invisible to every read.
        self.drive(remote, post(30, until=99))
        lost = self.attempt()
        self.assertEqual("failed", publication(self.history(), lost)["state"])
        remote.items.extend(remote.hidden)
        remote.hidden = []

        report = self.drive(remote, silent)

        # The resume's sync finds the late comment: nothing is retried.
        self.assertEqual("published", publication(self.history(), lost)["state"])
        self.assertNotIn("instead of posting a new one", self.reviewer.prompts[0])
        self.assertEqual(1, remote.receipts(lost))
        self.assertEqual(rc.APPROVED_END, report.status)

    def test_a_confirmed_absence_is_retried_once_idempotently(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        self.drive(remote, silent)
        lost = self.attempt()

        self.drive(remote, post(40))
        retry = self.attempt()

        self.assertIn(lost, self.reviewer.prompts[0])
        self.assertIn("instead of posting a new one", self.reviewer.prompts[0])
        self.assertEqual("superseded", publication(self.history(), lost)["state"])
        self.assertEqual("published", publication(self.history(), retry)["state"])
        self.assertEqual(retry, check_of(self.history(), lost)["retried_by"])
        self.assertEqual(lost, check_of(self.history(), retry)["retry_of"])
        self.assertEqual(1, remote.receipts(retry))
        # The budget is spent: a later dispatch carries no retry directive.
        self.drive(remote, post(50))
        self.assertNotIn("instead of posting a new one", self.reviewer.prompts[0])

    def test_a_failed_retry_is_recorded_and_not_retried_again(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        self.drive(remote, silent)
        lost = self.attempt()

        report = self.drive(remote, silent)
        retry = self.attempt()
        self.drive(remote, silent)

        self.assertEqual("failed", publication(self.history(), retry)["state"])
        self.assertTrue([w for w in self.warnings(report) if retry in w and "not retried again" in w])
        self.assertNotIn(lost, self.reviewer.prompts[0])
        self.assertNotIn("instead of posting a new one", self.reviewer.prompts[0])

    def test_a_persistent_read_failure_is_a_verification_error(self) -> None:
        remote = DelayedRemote(th.CLAIMED)

        report = self.drive(remote, unreadable_after_posting)

        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("publication_unverified", report.stop_reason)
        stopped = report.stopped_because or ""
        self.assertIn("could not be verified", stopped)
        self.assertNotIn("not observed", stopped)
        self.assertEqual([1.0, 2.0, 4.0], self.sleeps)
        self.assertEqual(1, len(self.reviewer.prompts))
        attempt = self.attempt()
        self.assertEqual("verification_error", publication(self.history(), attempt)["state"])
        check = check_of(self.history(), attempt)
        self.assertEqual(3, check["rereads"])
        self.assertIn("HTTP 502", check["last_error"])
        (event,) = self.events()
        self.assertEqual("verification_error", event["status"])
        # Nothing was published again, and the failed reads left no new comment.
        self.assertEqual(1, remote.receipts(attempt))

    def test_a_resume_verifies_the_original_publication_before_dispatching(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        self.drive(remote, unreadable_after_posting)
        unverified = self.attempt()
        # The comment is visible once the host answers again.
        remote.items.extend(remote.hidden)
        remote.hidden, remote.fail_after = [], None

        report = self.drive(remote, silent)

        self.assertEqual("published", publication(self.history(), unverified)["state"])
        self.assertNotIn("instead of posting a new one", self.reviewer.prompts[0])
        self.assertEqual(rc.APPROVED_END, report.status)
        self.assertEqual(1, remote.receipts(unverified))

    def test_a_resume_that_still_cannot_read_stops_without_dispatching(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        self.drive(remote, unreadable_after_posting)
        # The history check of the resume succeeds, the verification read fails.
        remote.hidden, remote.reads, remote.fail_after = [], 0, 1

        report = self.drive(remote, silent)

        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("publication_unverified", report.stop_reason)
        self.assertEqual([], self.reviewer.prompts)

    def test_a_resume_that_finds_the_original_absent_retries_it_once(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        self.drive(remote, unreadable_without_posting)
        unverified = self.attempt()
        remote.fail_after = None

        self.drive(remote, post(40))

        self.assertIn(unverified, self.reviewer.prompts[0])
        self.assertIn("instead of posting a new one", self.reviewer.prompts[0])
        self.assertEqual("superseded", publication(self.history(), unverified)["state"])


class ReviewRereadTests(_RereadCases):
    stage = "review"


class RereviewRereadTests(_RereadCases):
    stage = "rereview"


class RuntimeReviewPublicationTests(RunCycleTestCase):
    class Remote(th.FakeRemote):
        def publish_review(self, repo_id, change_request_id, body):
            self.items.append(replace(th.comment(len(self.items) + 1, None), body=body))

    def test_temporary_ids_publish_with_canonical_ids_and_preserve_verdict(self):
        for role, status, local_id, blocks in (
                ("review", "APPROVED", "REV-T1", False),
                ("review", "APPROVED", "local_1", False),
                ("rereview", "CHANGES_REQUESTED", "REV-TMP-1", True)):
            with self.subTest(role=role):
                remote = self.Remote()
                finding = dict(id=local_id, title="A finding", path="src/code.py",
                               description="Evidence", severity="medium", status="open",
                               blocks_approval=blocks)
                fields = dict(change_request_id=REQUEST, head_sha=remote.head,
                              reviewed_head_sha=remote.head, blocking_findings=[local_id] if blocks else [])
                if role == "review":
                    fields["findings"] = [finding]
                else:
                    fields.update(new_findings=[finding], verified_findings=[])
                reviewer = Scripted("claude", reviews=[block(status, **fields)])
                report = self.run_cycle(Scripted("codex", resolutions=[block("BLOCKED")]), reviewer,
                                        start_from=role, change_request_id=REQUEST, history_remote=remote)
                self.assertIn("REV-[0-9]{3,} (for example REV-001)", reviewer.dispatched[0])
                self.assertEqual(status, report.verdict, report.stopped_because)
                self.assertEqual(1, len(remote.items))
                receipt, = rc.stage_evidence(remote.items[0].body)
                self.assertEqual(status, receipt["status"])
                self.assertEqual([dict(id="REV-001", status="open")], receipt["finding_outcomes"])
                recovered = rc.recover_comment_history(remote.items, trusted_authors=("reviewer",))
                self.assertEqual([("REV-001", blocks)], [(f.id, f.blocks_approval) for f in recovered.findings])
                self.assertEqual(int(blocks), report.stage_details[0].findings["findings_blocking"])

    PRIOR = (dict(id="REV-001", title="First finding", path="src/first.py",
                  description="Evidence", severity="medium", status="open", blocks_approval=True),
             dict(id="REV-002", title="Second finding", path="src/second.py",
                  description="Evidence", severity="low", status="open", blocks_approval=True))

    def review_then_rereview(self, new):
        """Publish two findings, then rereview them as still open plus `new`."""
        remote = self.Remote()
        fields = dict(change_request_id=REQUEST, head_sha=remote.head, reviewed_head_sha=remote.head)
        options = dict(change_request_id=REQUEST, history_remote=remote, trusted_authors=("reviewer",))

        def stage(role, **values):
            reviewer = Scripted("claude", reviews=[block("CHANGES_REQUESTED", **fields, **values)])
            return self.run_cycle(Scripted("codex", resolutions=[block("BLOCKED")]), reviewer,
                                  start_from=role, **options)

        stage("review", findings=list(self.PRIOR), blocking_findings=["REV-001", "REV-002"])
        self.assertEqual(1, len(remote.items))
        report = stage("rereview", new_findings=[new],
                       verified_findings=[dict(item, status="still_open") for item in self.PRIOR],
                       blocking_findings=["REV-001", "REV-002", new["id"]])
        return remote, report

    def test_637_rereview_publishes_prior_and_new_findings_with_stable_ids(self):
        for local_id in ("REV-003", "REV-TMP-1", "REV-001"):
            with self.subTest(local_id=local_id):
                new = dict(id=local_id, title="Third finding", path="src/third.py",
                           description="Evidence", severity="medium", status="open",
                           blocks_approval=True)
                remote, report = self.review_then_rereview(new)

                self.assertEqual("CHANGES_REQUESTED", report.verdict, report.stopped_because)
                self.assertEqual(2, len(remote.items), report.stopped_because)
                receipt, = rc.stage_evidence(remote.items[1].body)
                self.assertEqual(["REV-001", "REV-002", "REV-003"],
                                 sorted(item["id"] for item in receipt["finding_outcomes"]))
                recovered = rc.recover_comment_history(remote.items, trusted_authors=("reviewer",))
                self.assertEqual(
                    [("REV-001", "First finding", "open"), ("REV-002", "Second finding", "open"),
                     ("REV-003", "Third finding", "open")],
                    sorted((f.id, f.title, f.status) for f in recovered.findings))

    def test_637_the_same_finding_as_verified_and_new_is_refused_and_kept(self):
        remote, report = self.review_then_rereview(dict(self.PRIOR[0]))

        self.assertEqual("BLOCKED", report.status)
        self.assertEqual("publication_unverified", report.stop_reason)
        self.assertEqual(1, len(remote.items))
        self.assertIn("duplicate id 'REV-001'", report.explain())
        path = required(rc.save_decisions(report, self.home / "decisions"))
        rejected = json.loads(path.read_text(encoding="utf-8"))["rejected_review"]
        self.assertEqual(["REV-001"], [item["id"] for item in rejected["new_findings"]])
        self.assertEqual(["REV-001", "REV-002"],
                         [item["id"] for item in rejected["verified_findings"]])

    def test_rejected_review_preserves_original_findings_in_decisions_record(self):
        finding = dict(id="REV-TMP-1", title="A finding", path="src/code.py",
                       description="Evidence", severity="medium", status="open", blocks_approval=True)
        for entries, error in (([finding, {**finding, "title": "Another"}], "duplicate id"),
                               ([{**finding, "path": None}], "invalid path"),
                               ([{key: value for key, value in finding.items() if key != "status"}],
                                "invalid status")):
            with self.subTest(error=error):
                remote = self.Remote()
                result = block("CHANGES_REQUESTED", change_request_id=REQUEST, head_sha=remote.head,
                               reviewed_head_sha=remote.head, blocking_findings=["REV-TMP-1"],
                               new_findings=entries, verified_findings=[])
                report = self.run_cycle(Scripted("codex"), Scripted("claude", reviews=[result]),
                                        start_from="rereview", change_request_id=REQUEST, history_remote=remote)
                self.assertEqual("BLOCKED", report.status)
                self.assertEqual("publication_unverified", report.stop_reason)
                self.assertEqual([], remote.items)
                path = required(rc.save_decisions(report, self.home / "decisions"))
                self.assertIn(f"'REV-TMP-1' has {error}", report.explain())
                self.assertIn(str(path), report.explain())
                rejected = json.loads(path.read_text(encoding="utf-8"))["rejected_review"]
                self.assertEqual("CHANGES_REQUESTED", rejected["status"])
                self.assertEqual(entries, rejected["new_findings"])
                self.assertEqual(["REV-TMP-1"], rejected["blocking_findings"])

    def test_interrupted_review_does_not_publish_and_relaunch_assigns_ids(self):
        remote = self.Remote()
        finding = dict(id="REV-001", title="A finding", path="src/code.py",
                       description="Evidence", severity="low", status="open",
                       blocks_approval=False)
        fields = dict(change_request_id=REQUEST, head_sha=remote.head,
                      reviewed_head_sha=remote.head, blocking_findings=[], findings=[finding])
        options = dict(start_from="review", change_request_id=REQUEST,
                       history_remote=remote, trusted_authors=("reviewer",))
        interrupted = Scripted("claude", reviews=[block("BLOCKED", **fields)])
        self.run_cycle(Scripted("codex"), interrupted, **options)
        self.assertEqual([], remote.items)

        completed = Scripted("claude", reviews=[block("APPROVED", **fields)])
        report = self.run_cycle(Scripted("codex"), completed, **options)
        self.assertEqual(rc.APPROVED_END, report.status, report.notes)
        self.assertEqual(1, len(remote.items))
        recovered = rc.recover_comment_history(remote.items, trusted_authors=("reviewer",))
        self.assertEqual(["REV-001"], [item.id for item in recovered.findings])
        self.assertIsNotNone(recovered.active_review)

    def test_uncertain_runtime_post_is_confirmed_without_a_duplicate(self):
        class UncertainRemote(self.Remote):
            def publish_review(self, repo_id, change_request_id, body):
                super().publish_review(repo_id, change_request_id, body)
                raise rc.CycleDriverError("POST response lost")

        remote = UncertainRemote()
        result = block("APPROVED", change_request_id=REQUEST, head_sha=remote.head,
                       reviewed_head_sha=remote.head, blocking_findings=[], findings=[])
        report = self.run_cycle(Scripted("codex"), Scripted("claude", reviews=[result]),
                                start_from="review", change_request_id=REQUEST,
                                history_remote=remote, trusted_authors=("reviewer",))
        self.assertEqual(rc.APPROVED_END, report.status, report.notes)
        self.assertEqual(1, len(remote.items))

    def test_explicit_resolve_receives_canonical_four_review_history(self):
        remote = self.Remote()
        for number, (title, status) in enumerate([
                ("Adoption stage", "BLOCKED"),
                ("Stale quota checkpoint", "REVIEW_PASSED_AWAITING_CI"),
                ("Adoption stage", "REVIEW_PASSED_AWAITING_CI"),
                ("Stale lock", "REVIEW_PASSED_AWAITING_CI")], 1):
            receipt = dict(schema=2, repo=REPO, change_request_id=REQUEST,
                           stage="review", head_sha=remote.head,
                           attempt_id=f"attempt-{number}", status=status,
                           finding_outcomes=[dict(id="REV-001", status="open")])
            body = "\n".join([
                f"#### [CCR-20261130-{number:03}] · reviewer · openai/model→? · high · schema:2",
                f"#### [REV-001] · low · open · - · blocks:no — {title}",
                "<!-- code-cycle-stage " + json.dumps(receipt) + " -->",
            ])
            remote.items.append(th.comment(number, None, extra=body))

        class Resolver(Scripted):
            def spoken(self, task):
                self.prompt = task
                return block("BLOCKED")

        resolver = Resolver("codex")
        # Stop only from the deliberately blocked fixture resolver, after it
        # has received all three completed findings with canonical IDs.
        self.run_cycle(resolver, Scripted("claude"), start_from="resolve",
                       change_request_id=REQUEST, history_remote=remote,
                       trusted_authors=("reviewer",))
        self.assertIn("Runtime-reconciled finding history", resolver.prompt)
        for title in ("Stale quota checkpoint", "Adoption stage", "Stale lock"):
            self.assertIn(title, resolver.prompt)
        for finding_id in ("REV-002", "REV-003", "REV-004"):
            self.assertIn(finding_id, resolver.prompt)


# The shared cases run through the two classes above, not on their own.
del _RereadCases


class ResolveKeepsItsSingleReadTests(RunCycleTestCase):
    """`resolve` belongs to #364's mechanism and is not re-read."""

    def test_a_resolve_publication_is_not_waited_for(self) -> None:
        remote = DelayedRemote(th.CLAIMED)
        sleeps: list[float] = []

        class Publishing(Scripted):
            def dispatch(self, target, task, **kwargs):
                attempt = re.search(r"Runtime attempt_id: ([^. ]+)\.", task).group(1)
                remote.items.append(th.comment(40, "triage", 2, "resolved",
                                               extra=th._receipt(attempt)))
                return super().dispatch(target, task, **kwargs)

        report = self.run_cycle(
            Publishing("codex", resolutions=[th.claimed()]),
            Scripted("claude", reviews=[APPROVED]), start_from="resolve",
            change_request_id=REQUEST, history_remote=remote,
            trusted_authors=("reviewer",), publication_sleep=sleeps.append)

        # Only the rereview that follows is re-read; the resolve stage is not.
        self.assertEqual([1.0, 2.0, 4.0], sleeps)
        self.assertFalse([w for w in report.stage_details[0].warnings if "not observed" in w])
        self.assertEqual("resolve", report.stages[0].role)


if __name__ == "__main__":
    unittest.main()
