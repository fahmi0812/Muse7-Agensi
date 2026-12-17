"""Tests for TaintGuard."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.taint_guard import TaintGuard


class TestTaintGuard(unittest.TestCase):
    def test_scrub_secrets(self):
        tg = TaintGuard()
        raw = (
            "My OpenAI key is sk-proj-1234567890abcdefghijklmnopqrstuvwxyz "
            "and GitHub pat is ghp_abcdefghijklmnopqrstuvwxyz0123456789."
        )
        scrubbed = tg.scrub_secrets(raw)
        self.assertNotIn("sk-proj", scrubbed)
        self.assertNotIn("ghp_", scrubbed)
        self.assertIn("[REDACTED:OPENAI_KEY]", scrubbed)
        self.assertIn("[REDACTED:GITHUB_PAT]", scrubbed)

    def test_evaluate_command_policy(self):
        tg = TaintGuard()
        ok, _ = tg.evaluate_command("python3 -m unittest")
        self.assertTrue(ok)

        ok, msg = tg.evaluate_command("swapoff -a")
        self.assertFalse(ok)
        self.assertIn("denied pattern", msg)

        ok, msg = tg.evaluate_command("cat .env")
        self.assertFalse(ok)
        self.assertIn("protected path", msg)

    def test_evaluate_command_enforces_protected_paths_with_tilde_and_expanded(self):
        tg = TaintGuard(
            protected_paths=[".env", ".env.*", ".git/hooks", ".ssh/id_", "~/.config/muse/vault"]
        )
        ok_tilde, msg_tilde = tg.evaluate_command("cat ~/.config/muse/vault/token")
        self.assertFalse(ok_tilde)
        self.assertIn("protected path", msg_tilde)

        expanded_key = Path.home() / ".config/muse/vault/key"
        ok_exp, msg_exp = tg.evaluate_command(f"cat {expanded_key}")
        self.assertFalse(ok_exp)
        self.assertIn("protected path", msg_exp)

        ok_other_home, msg_other = tg.evaluate_command("cat /home/otheruser/.config/muse/vault/key")
        self.assertFalse(ok_other_home)
        self.assertIn("protected path", msg_other)

        self.assertTrue(tg.evaluate_command("cp .env.example .env")[0])
        self.assertTrue(tg.evaluate_command("cat .env.sample")[0])
        self.assertTrue(tg.evaluate_command("cat .env.template")[0])
        self.assertTrue(tg.evaluate_command("python3 setup.env.sh")[0])


if __name__ == "__main__":
    unittest.main()
