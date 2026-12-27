"""pr-workspace.sh must never discard work that exists only on this machine.

Runs the real script and real Git against a local bare repository. A small `git` wrapper
sends the GitHub URL there and leaves everything else alone.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / 'plugins/babysitter/scripts/pr-workspace.sh'
URL = 'https://github.com/test/repo.git'


class KeepsWorkTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        home, tools = self.root / 'home', self.root / 'bin'
        home.mkdir()
        tools.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(('GIT_', 'BABYSITTER_'))}
        self.env.update(HOME=str(home), GIT_CONFIG_GLOBAL=str(home / '.gitconfig'),
                        GIT_CONFIG_NOSYSTEM='1', TMPDIR=str(self.root),
                        PATH=f'{tools}:{os.environ["PATH"]}')
        for person in ('AUTHOR', 'COMMITTER'):
            self.env[f'GIT_{person}_NAME'] = 'Test'
            self.env[f'GIT_{person}_EMAIL'] = 'test@example.invalid'
        self.remote = self.root / 'remote.git'
        (tools / 'gh').write_text('#!/bin/sh\nexit 1\n')
        (tools / 'gh').chmod(0o755)
        (tools / 'git').write_text(
            f'#!{sys.executable}\n'
            'import os, subprocess, sys\n'
            'args = sys.argv[1:]\n'
            'pushed = "push" in args and "origin" in args\n'
            'if os.environ.get("BREAK_REV_LIST") and "rev-list" in args: sys.exit(128)\n'
            'if {"clone", "fetch", "push"} & set(args):\n'
            ' if os.environ.get("OFFLINE"): sys.exit(128)\n'
            f' args = [{str(self.remote)!r} if a in ("origin", {URL!r}) else a for a in args]\n'
            ' if "fetch" in args and not any("refs/pull/" in a for a in args):\n'
            '  args.append("+refs/heads/*:refs/remotes/origin/*")\n'
            f'result = subprocess.call([{shutil.which("git")!r}, *args])\n'
            # Pushing to a named remote also moves its tracking branch. The path swapped in
            # above has no name, so do that part here.
            'if pushed and result == 0:\n'
            ' at = args.index("push")\n'
            f' subprocess.check_call([{shutil.which("git")!r}, *args[:at], "fetch", "-q",'
            f' {str(self.remote)!r}, "+refs/heads/*:refs/remotes/origin/*"])\n'
            'sys.exit(result)\n')
        (tools / 'git').chmod(0o755)
        self.git(self.root, 'init', '-q', '--bare', '--initial-branch=master', str(self.remote))
        self.seed = self.root / 'seed'
        self.git(self.root, 'init', '-q', '--initial-branch=master', str(self.seed))
        self.commit(self.seed, 'base')
        self.git(self.seed, 'push', '-q', str(self.remote), 'HEAD:master')
        self.commit(self.seed, 'author work')
        self.publish()
        self.clone = self.root / 'cache/repos/test__repo'
        self.worktree = self.run_script('--branch', 'feature', code=0)[0]

    def git(self, path, *args, check=True):
        return subprocess.run(['git', '-C', str(path), *args], env=self.env,
                              capture_output=True, text=True, check=check).stdout.strip()

    def commit(self, path, message):
        self.git(path, 'commit', '-q', '--allow-empty', '-m', message)
        return self.git(path, 'rev-parse', 'HEAD')

    def publish(self):
        """The author (force-)pushes; GitHub moves refs/pull/1/head with the branch."""
        self.git(self.seed, 'push', '-q', '--force', str(self.remote),
                 'HEAD:refs/heads/feature', 'HEAD:refs/pull/1/head')

    def run_script(self, *args, code):
        result = subprocess.run([str(SCRIPT), '--repo', 'test/repo', '--pr', '1',
                                 '--root', str(self.root / 'cache'), *args],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return Path(result.stdout.strip()), result.stderr

    def head(self):
        return self.git(self.worktree, 'rev-parse', 'HEAD')

    def test_unsent_commit_survives_reuse_and_remove(self):
        fix = self.commit(self.worktree, 'finished fix')
        path, message = self.run_script('--branch', 'feature', code=4)
        self.assertEqual(path, self.worktree)
        self.assertIn('finished fix', message)
        self.assertIn('1 commit(s) that could not be found on GitHub', message)
        self.run_script('--remove', code=4)
        self.assertEqual(self.head(), fix)

    def test_unsent_commit_on_another_checked_out_branch_survives(self):
        self.git(self.worktree, 'checkout', '-q', '--detach')
        fix = self.commit(self.worktree, 'detached fix')
        self.run_script('--branch', 'feature', code=4)
        self.run_script('--remove', code=4)
        self.assertEqual(self.head(), fix)

    def test_unsent_commit_survives_when_only_its_branch_is_left(self):
        fix = self.commit(self.worktree, 'finished fix')
        shutil.rmtree(self.worktree)
        self.run_script('--branch', 'feature', code=4)
        self.run_script('--remove', code=4)
        self.assertEqual(self.git(self.clone, 'rev-parse', 'babysitter/pr-1'), fix)
        self.run_script('--remove', '--discard', code=0)
        self.run_script('--branch', 'feature', code=0)

    def test_uncommitted_file_survives_remove(self):
        note = self.worktree / 'note.txt'
        note.write_text('mine')
        # A user who hides untracked files must not lose them to that setting.
        self.git(self.root, 'config', '--global', 'status.showUntrackedFiles', 'no')
        self.run_script('--remove', code=4)
        self.run_script('--branch', 'feature', code=4)
        self.assertEqual(note.read_text(), 'mine')

    def test_refusal_names_files_and_commits_together(self):
        self.commit(self.worktree, 'finished fix')
        (self.worktree / 'note.txt').write_text('mine')
        for args in (('--branch', 'feature'), ('--remove',)):
            message = self.run_script(*args, code=4)[1]
            self.assertIn('?? note.txt', message)
            self.assertIn('finished fix', message)
            self.assertIn('1 uncommitted change(s) and 1 commit(s)', message)
            self.assertIn(f'{SCRIPT} --repo test/repo --pr 1', message)

    def test_unreadable_or_foreign_folder_is_left_alone(self):
        (self.worktree / '.git').unlink()
        (self.worktree / 'note.txt').write_text('mine')
        self.run_script('--branch', 'feature', code=4)
        self.run_script('--remove', code=4)
        shutil.rmtree(self.clone)
        self.run_script('--remove', code=4)
        self.assertEqual((self.worktree / 'note.txt').read_text(), 'mine')

    def test_unsent_commit_is_kept_when_github_cannot_be_reached(self):
        fix = self.commit(self.worktree, 'finished fix')
        self.env['OFFLINE'] = '1'
        self.run_script('--remove', code=4)
        self.assertEqual(self.head(), fix)

    def test_discard_deletes_unsent_work_but_only_with_remove(self):
        self.commit(self.worktree, 'unwanted')
        (self.worktree / 'junk').write_text('junk')
        self.run_script('--branch', 'feature', '--discard', code=2)
        self.assertTrue((self.worktree / 'junk').exists())
        self.run_script('--remove', '--discard', code=0)
        self.assertFalse(self.worktree.exists())
        self.run_script('--branch', 'feature', code=0)

    def test_sent_commit_does_not_block_reuse_or_remove(self):
        self.commit(self.worktree, 'sent fix')
        self.git(self.worktree, 'push', '-q', 'origin', 'HEAD:refs/heads/feature')
        self.run_script('--branch', 'feature', code=0)
        self.run_script('--remove', code=0)
        self.assertFalse(self.worktree.exists())

    def test_author_force_push_does_not_block_reuse_or_remove(self):
        for step in ('--branch', '--remove'):
            self.git(self.seed, 'reset', '-q', '--hard', 'HEAD~1')
            rewritten = self.commit(self.seed, f'author rewrote it before {step}')
            self.publish()
            if step == '--branch':
                self.run_script('--branch', 'feature', code=0)
                self.assertEqual(self.head(), rewritten)
            else:
                self.git(self.clone, 'fetch', '-q', '--prune', 'origin')
                self.run_script('--remove', code=0)
                self.assertFalse(self.worktree.exists())

    def test_sent_fix_the_author_later_dropped_does_not_block(self):
        """The author rewrote the branch: the fix reached GitHub, and dropping it was their call."""
        for step in ('--branch', '--remove'):
            self.commit(self.worktree, f'sent fix before {step}')
            self.git(self.worktree, 'push', '-q', 'origin', 'HEAD:refs/heads/feature')
            self.commit(self.seed, f'author went another way before {step}')
            self.publish()
            self.git(self.clone, 'fetch', '-q', '--prune', 'origin')
            self.run_script(*(['--branch', 'feature'] if step == '--branch' else ['--remove']), code=0)
        self.assertFalse(self.worktree.exists())

    def test_unsent_fix_on_top_of_a_dropped_one_still_survives(self):
        self.commit(self.worktree, 'sent fix')
        self.git(self.worktree, 'push', '-q', 'origin', 'HEAD:refs/heads/feature')
        self.publish()
        fix = self.commit(self.worktree, 'unsent fix')
        message = self.run_script('--branch', 'feature', code=4)[1]
        self.assertIn('1 commit(s) that could not be found on GitHub', message)
        self.assertEqual(self.head(), fix)

    def test_worktree_from_before_start_was_recorded(self):
        """Older versions left no start ref; an author force-push must still not block."""
        for message in ('rewritten', 'rewritten again'):
            self.git(self.clone, 'update-ref', '-d', 'refs/babysitter/pr-1/start')
            self.git(self.seed, 'reset', '-q', '--hard', 'HEAD~1')
            self.commit(self.seed, message)
            self.publish()
            self.run_script('--branch', 'feature', code=0)

    def test_work_is_kept_when_git_cannot_answer(self):
        self.env['BREAK_REV_LIST'] = '1'
        self.run_script('--remove', code=4)
        self.assertTrue(self.worktree.exists())

    def test_hidden_submodule_change_survives(self):
        module = self.worktree / 'module'
        self.git(self.worktree, 'init', '-q', 'module')
        self.commit(module, 'module')
        self.git(self.worktree, 'add', 'module')
        self.commit(self.worktree, 'add module')
        self.git(self.worktree, 'push', '-q', 'origin', 'HEAD:refs/heads/feature')
        self.git(self.root, 'config', '--global', 'diff.ignoreSubmodules', 'all')
        (module / 'note.txt').write_text('mine')
        self.run_script('--remove', code=4)
        self.assertEqual((module / 'note.txt').read_text(), 'mine')

    def test_paused_rebase_is_left_alone(self):
        git_dir = Path(self.git(self.worktree, 'rev-parse', '--absolute-git-dir'))
        (git_dir / 'rebase-merge').mkdir()
        for args in (('--branch', 'feature'), ('--remove',)):
            self.assertIn('has an unfinished rebase; nothing', self.run_script(*args, code=4)[1])
        (self.worktree / 'note.txt').write_text('mine')
        message = self.run_script('--remove', code=4)[1]
        self.assertIn('an unfinished rebase and 1 uncommitted change(s)', message)
        self.assertIn('?? note.txt', message)
        self.assertTrue(self.worktree.exists())

    def test_messages_never_print_an_unquoted_branch_or_path(self):
        hostile = 'x;touch${IFS}PWNED'
        self.git(self.seed, 'push', '-q', str(self.remote), f'HEAD:refs/heads/{hostile}')
        self.commit(self.worktree, 'finished fix')
        self.assertNotIn(hostile, self.run_script('--branch', hostile, code=4)[1])

    def test_squash_merged_pr_with_deleted_branch_can_be_removed(self):
        fix = self.commit(self.worktree, 'sent fix')
        self.git(self.worktree, 'push', '-q', 'origin', 'HEAD:refs/heads/feature')
        self.git(self.remote, 'update-ref', 'refs/pull/1/head', fix)
        self.git(self.remote, 'update-ref', '-d', 'refs/heads/feature')
        self.git(self.clone, 'update-ref', '-d', 'refs/remotes/origin/feature')
        self.run_script('--remove', code=0)
        self.assertFalse(self.worktree.exists())


if __name__ == '__main__':
    unittest.main()
