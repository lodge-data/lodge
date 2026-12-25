"""Real worktree/cache isolation regressions for frontend dependency warming."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workspace_dependencies import find_node_modules_source, lockfile_hash, warm_node_modules


class WorkspaceDependenciesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.root = self.root.resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.write_lock(self.repo, "old-lock")
        self.git("add", ".")
        self.git(
            "-c", "user.name=Test", "-c", "user.email=test@lodge.local", "commit", "-qm", "fixture"
        )
        self.workspace = self.root / "workspace"
        self.git("worktree", "add", "--quiet", "--detach", str(self.workspace), "HEAD")
        self.write_lock(self.workspace, "new-lock")
        self.cache = self.root / "cache"
        self.old_modules = self.modules(self.repo, "old-dependencies")
        self.environment = patch.dict(os.environ, {"LODGE_NODE_MODULES_SOURCE": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def git(self, *arguments):
        return subprocess.run(
            ["git", "-C", str(self.repo), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )

    @staticmethod
    def write_lock(repo, content):
        lock = repo / "frontend" / "package-lock.json"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(content)

    @staticmethod
    def modules(repo, content):
        directory = repo / "frontend" / "node_modules"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "installed-version").write_text(content)
        return directory

    def matching_sibling(self):
        sibling = self.root / "sibling"
        self.git("worktree", "add", "--quiet", "--detach", str(sibling), "HEAD")
        self.write_lock(sibling, "new-lock")
        return self.modules(sibling, "matching-dependencies")

    def test_new_workspace_does_not_reuse_source_checkouts_old_cache(self):
        old_cache = self.cache / "node_modules" / lockfile_hash(self.repo)
        old_cache.mkdir(parents=True)
        (old_cache / "installed-version").write_text("wrong-cached-dependencies")
        source = self.matching_sibling()
        result = warm_node_modules(self.repo, self.workspace, self.cache)
        target = self.workspace / "frontend" / "node_modules" / "installed-version"
        self.assertEqual(target.read_text(), "matching-dependencies")
        self.assertIn(lockfile_hash(self.workspace), result)
        self.assertEqual(target.stat().st_ino, (source / "installed-version").stat().st_ino)

    def test_wrong_checkout_and_override_are_not_matching_sources(self):
        source = self.matching_sibling()
        with patch.dict(os.environ, {"LODGE_NODE_MODULES_SOURCE": str(self.old_modules)}):
            self.assertEqual(
                find_node_modules_source(self.repo, lockfile_hash(self.workspace)), source
            )

    def test_matching_override_is_accepted(self):
        source = self.matching_sibling()
        with patch.dict(os.environ, {"LODGE_NODE_MODULES_SOURCE": str(source)}):
            self.assertEqual(
                find_node_modules_source(self.repo, lockfile_hash(self.workspace)), source
            )

    def test_without_matching_dependencies_the_workspace_stays_cold(self):
        result = warm_node_modules(self.repo, self.workspace, self.cache)
        self.assertIn("no matching source tree", result)
        self.assertFalse((self.workspace / "frontend" / "node_modules").exists())

    def test_failed_copy_does_not_publish_a_partial_cache(self):
        self.matching_sibling()
        real_run = subprocess.run

        def fail_copy(arguments, **kwargs):
            if arguments[:2] == ["cp", "-al"]:
                staged = Path(arguments[-1])
                staged.mkdir()
                (staged / "partial").write_text("incomplete")
                raise subprocess.CalledProcessError(1, arguments, stderr="No space left on device")
            return real_run(arguments, **kwargs)

        with patch("workspace_dependencies.subprocess.run", side_effect=fail_copy):
            with self.assertRaises(subprocess.CalledProcessError):
                warm_node_modules(self.repo, self.workspace, self.cache)
        self.assertFalse((self.cache / "node_modules" / lockfile_hash(self.workspace)).exists())
        self.assertFalse((self.workspace / "frontend/node_modules").exists())
        warm_node_modules(self.repo, self.workspace, self.cache)
        self.assertEqual(
            (self.workspace / "frontend/node_modules/installed-version").read_text(),
            "matching-dependencies",
        )

    def test_failed_target_copy_preserves_complete_cache(self):
        self.matching_sibling()
        warm_node_modules(self.repo, self.workspace, self.cache)
        target = self.workspace / "frontend/node_modules"
        shutil.rmtree(target)
        real_run = subprocess.run

        def fail_copy(arguments, **kwargs):
            if arguments[:2] == ["cp", "-al"]:
                staged = Path(arguments[-1])
                staged.mkdir()
                raise subprocess.CalledProcessError(1, arguments)
            return real_run(arguments, **kwargs)

        with patch("workspace_dependencies.subprocess.run", side_effect=fail_copy):
            with self.assertRaises(subprocess.CalledProcessError):
                warm_node_modules(self.repo, self.workspace, self.cache)
        self.assertFalse(target.exists())
        self.assertTrue((self.cache / "node_modules" / lockfile_hash(self.workspace)).is_dir())

    def test_symlink_source_produces_durable_hardlinks(self):
        source = self.matching_sibling()
        shared = self.root / "shared-modules"
        source.rename(shared)
        source.symlink_to(shared, target_is_directory=True)
        warm_node_modules(self.repo, self.workspace, self.cache)
        store = self.cache / "node_modules" / lockfile_hash(self.workspace)
        target = self.workspace / "frontend/node_modules"
        self.assertFalse(store.is_symlink())
        self.assertFalse(target.is_symlink())
        shutil.rmtree(shared)
        self.assertEqual((target / "installed-version").read_text(), "matching-dependencies")

    def test_existing_target_is_preserved(self):
        self.modules(self.workspace, "existing-installation")
        self.assertEqual(
            warm_node_modules(self.repo, self.workspace, self.cache), "already present"
        )
        self.assertEqual(
            (self.workspace / "frontend/node_modules/installed-version").read_text(),
            "existing-installation",
        )

    def test_workspace_without_lockfile_is_skipped(self):
        (self.workspace / "frontend/package-lock.json").unlink()
        self.assertEqual(
            warm_node_modules(self.repo, self.workspace, self.cache),
            "no frontend lockfile; skipped",
        )


if __name__ == "__main__":
    unittest.main()
