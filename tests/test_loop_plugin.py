import unittest
from pathlib import Path

from loop_plugin import (
    PROTOCOL_TEXT,
    get_system_prompt,
    inject_loop_protocol,
    loop_until_verified,
    strip_tag,
    verify_response_tag,
    wrap_prompt,
)


CLAIM = "11\n[LOOP: VERIFIED | CYCLES: 1 | OPEN: 0]"
PROMPT = "Add 2, 3 and 7."


class LoopTests(unittest.TestCase):
    def test_default_instructions_match_shipped_protocol(self):
        protocol = Path(__file__).resolve().parents[1] / "LOOP_PROTOCOL.md"
        self.assertEqual(PROTOCOL_TEXT, protocol.read_text(encoding="utf-8").strip())

    def test_footer_is_a_claim_and_no_verifier_uses_one_round(self):
        result = loop_until_verified(lambda _: CLAIM, PROMPT)

        self.assertEqual(result["status"]["status"], "UNVERIFIED")
        self.assertEqual(result["rounds"], 1)
        self.assertFalse(result["status"]["verified"])
        self.assertTrue(verify_response_tag(CLAIM)["claimed_verified"])
        self.assertEqual(verify_response_tag(CLAIM + "\nMore text")["status"], "MISSING")
        self.assertEqual(strip_tag(CLAIM), "11")

    def test_real_check_requests_revision_and_accepts_the_fix(self):
        calls = []
        answers = iter([CLAIM, "12"])

        def generate(messages, *, max_output_tokens):
            self.assertEqual(max_output_tokens, 48)
            calls.append(messages)
            return next(answers)

        def check(candidate):
            if candidate.strip() == "12":
                return {"status": "pass"}
            return {"status": "retry", "feedback": "Expected exact total 12."}

        result = loop_until_verified(generate, PROMPT, verify=check, max_output_tokens=48)

        self.assertEqual((result["text"], result["rounds"]), ("12", 2))
        self.assertTrue(result["status"]["verified"])
        self.assertEqual([len(messages) for messages in calls], [2, 4])
        self.assertIn("Expected exact total 12.", calls[1][-1]["content"])

    def test_stalled_loop_tries_alternate_and_keeps_retry_context_short(self):
        calls = []
        draft = "oversized candidate " * 400

        def generate(messages):
            calls.append(messages)
            return draft

        result = loop_until_verified(
            generate, PROMPT, mode="HARDCORE",
            verify=lambda _: {"status": "retry", "feedback": "Check failed " + "!" * 800},
        )

        self.assertEqual((result["status"]["status"], result["rounds"]), ("PARTIAL", 3))
        self.assertEqual(result["status"]["reason"], "no_progress")
        self.assertEqual([len(messages) for messages in calls], [2, 3, 3])
        self.assertIn("different approach", calls[-1][-1]["content"])
        self.assertNotIn(draft, [message["content"] for message in calls[-1]])
        self.assertEqual(len(result["status"]["feedback"]), 400)

    def test_blocked_check_stops_immediately(self):
        result = loop_until_verified(
            lambda _: "Can you provide the input?", PROMPT,
            verify=lambda _: {"status": "blocked", "feedback": "Need source values."},
        )

        self.assertEqual((result["status"]["status"], result["rounds"]), ("BLOCKED", 1))
        self.assertEqual(result["status"]["feedback"], "Need source values.")

    def test_round_limits_and_invalid_options(self):
        for options, limit in [({"mode": "LITE"}, 1), ({"max_rounds": 2}, 2)]:
            with self.subTest(options=options):
                attempts = iter(["10", "11"])
                result = loop_until_verified(
                    lambda _: next(attempts), PROMPT,
                    verify=lambda text: {"status": "retry", "feedback": f"Check {text}."},
                    **options,
                )
                self.assertEqual((result["status"]["status"], result["rounds"]), ("PARTIAL", limit))
                self.assertEqual(result["status"]["reason"], "round_limit")

        with self.assertRaises(ValueError):
            loop_until_verified(lambda _: "12", PROMPT, max_rounds=0)
        with self.assertRaises(ValueError):
            loop_until_verified(lambda _: "12", PROMPT, verify=lambda _: {"status": "retry"})

    def test_prompt_adapters_preserve_existing_provider_instructions(self):
        block = {"type": "text", "text": "Original provider instruction."}
        original = [{"role": "system", "content": [block]}, {"role": "user", "content": PROMPT}]

        messages = inject_loop_protocol(original, "LITE")

        self.assertEqual(original[0]["content"], [block])
        self.assertEqual(messages[0]["content"][1], block)
        self.assertEqual(messages, inject_loop_protocol(messages, "LITE"))
        self.assertTrue(messages[0]["content"][0]["text"].startswith(PROTOCOL_TEXT))
        self.assertIn("Requested mode is LITE.", get_system_prompt("LITE"))
        self.assertTrue(wrap_prompt(PROMPT).endswith(PROMPT))
