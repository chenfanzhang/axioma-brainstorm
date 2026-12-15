"""Synthetic filename-only tests. No interaction with live user stores or CLIs."""
from pathlib import Path
import os
import re
import tempfile
import unittest
from unittest.mock import patch
import uuid

import sessions


class SessionPickerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, CODEX_HOME="", CLAUDE_CONFIG_DIR=""))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.uid = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.codex = self.home / ".codex/sessions/2026/12/15"
        self.file = f"rollout-2026-12-15T01-23-45-{self.uid}.jsonl"
        self.projects = self.home / ".claude/projects"
        self.agy = self.home / ".gemini/antigravity-cli/conversations"

    @staticmethod
    def put(path, stamp=1700000000):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"SYNTHETIC PRIVATE MESSAGE")
        os.utime(path, (stamp, stamp))

    def test_missing_or_unknown_store_is_empty(self):
        for name in ("codex", "claude", "gemini", "../", "other"):
            self.assertEqual(sessions.list_sources(name, None), [])

    def test_codex_does_not_open_transcripts_or_start_commands(self):
        self.put(self.codex / self.file)
        self.put(self.codex / f"wrong-{self.other}.jsonl")
        self.put(self.codex / self.file.replace(self.uid, "bad-id"))
        self.put(self.codex.parent / "invalid" / self.file.replace(self.uid, self.other))
        self.put(self.home / ".codex/session_index.jsonl")
        with patch("builtins.open", side_effect=AssertionError("opened file")), \
             patch("io.open", side_effect=AssertionError("opened file")), \
             patch("subprocess.Popen", side_effect=AssertionError("invoked CLI")):
            result = sessions.list_sources("codex", "/never/execute/this")
        self.assertEqual([i["id"] for i in result], [self.uid])
        self.assertEqual(set(result[0]), {"id", "label"})
        self.assertNotIn("PRIVATE", str(result))
        self.assertIn(self.uid[-6:], result[0]["label"])

    def test_profile_override_does_not_list_default_account_sessions(self):
        self.put(self.codex / self.file)
        self.put(self.projects / "sample" / f"{self.uid}.jsonl")
        with patch.dict(os.environ, CODEX_HOME=str(self.home / ".codex"),
                        CLAUDE_CONFIG_DIR=str(self.home / ".claude")):
            for agent in ("claude", "codex"):
                self.assertEqual(sessions.list_sources(agent)[0]["id"], self.uid)
        with patch.dict(os.environ, CODEX_HOME="custom", CLAUDE_CONFIG_DIR="custom"), \
                patch("os.scandir", side_effect=AssertionError("scanned default profile")):
            for agent in ("claude", "codex"):
                self.assertEqual(sessions.list_sources(agent), [])

    def test_claude_project_label_sanitized_and_no_subagents(self):
        home_prefix = re.sub(r"[^a-zA-Z0-9]", "-", str(self.home))
        project = self.projects / (home_prefix + "-演示\u202e<test>")
        self.put(project / f"{self.uid}.jsonl")
        self.put(project / "subagents" / f"{self.other}.jsonl")
        self.put(project / "agent-abcdef.jsonl")
        result = sessions.list_sources("claude", "claude")
        self.assertEqual([i["id"] for i in result], [self.uid])
        self.assertIn("演示", result[0]["label"])
        self.assertNotIn(home_prefix, result[0]["label"])
        self.assertNotRegex(result[0]["label"], r"[\u202e<>]")

    def test_agy_only_uuid_db_or_pb_dedup_and_sort(self):
        self.put(self.agy / f"{self.uid}.pb", 100)
        self.put(self.agy / f"{self.uid}.db", 300)
        self.put(self.agy / f"{self.other}.pb", 200)
        self.put(self.agy / f"{self.other}.db-wal", 400)
        self.put(self.agy / f"{uuid.uuid4()}.db.bak")
        self.put(self.agy / "not-a-uuid.db")
        self.put(self.agy / f"{uuid.UUID(int=0)}.pb")
        self.assertEqual([r["id"] for r in sessions.list_sources("gemini", "agy")],
                         [self.uid, self.other])

    def test_symlinked_store_directories_and_files_ignored(self):
        other = self.home / "outside"
        data = other / f"{self.uid}.jsonl"
        self.put(data)
        (self.projects / "p").mkdir(parents=True)
        (self.projects / "p" / data.name).symlink_to(data)
        (self.projects / "q").symlink_to(other, target_is_directory=True)
        self.assertEqual(sessions.list_sources("claude", None), [])
        (self.home / ".gemini").symlink_to(other, target_is_directory=True)
        self.put(other / "antigravity-cli/conversations" / f"{self.other}.db")
        self.assertEqual(sessions.list_sources("gemini", None), [])

    def test_bounded_by_mtime_not_start_date(self):
        ids = [str(uuid.uuid4()) for _ in range(43)]
        for n, uid in enumerate(ids):
            self.put(self.codex / self.file.replace(self.uid, uid), 100 + n)
        result = sessions.list_sources("codex", None)
        self.assertEqual([r["id"] for r in result], ids[::-1][:40])


if __name__ == "__main__":
    unittest.main()
