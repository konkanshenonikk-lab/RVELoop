"""Loop Engineering prompt adapters and a bounded, verifier-driven loop."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

__all__ = [
    "PROTOCOL_TEXT",
    "build_header",
    "get_system_prompt",
    "inject_loop_protocol",
    "wrap_prompt",
    "verify_response_tag",
    "strip_tag",
    "estimate_tokens",
    "loop_until_verified",
]

_BUNDLED_PROTOCOL = (
    '# LOOP ENGINEERING PROTOCOL v2.5\n'
    '\n'
    '## 1. Set the goal\n'
    '\n'
    "Identify each requested deliverable and the checks that would show it is ready. Resolve routine gaps with safe, reversible assumptions. Ask a short question when missing information or permission prevents meaningful progress. Work within the user's scope and the host's permissions.\n"
    '\n'
    '## 2. Set priorities\n'
    '\n'
    'Fix blockers for the requested outcome first. Then complete the remaining work in dependency order, including requested features.\n'
    '\n'
    '## 3. Work and check\n'
    '\n'
    'In AUTO, use LITE for simple work and HARDCORE for complex or uncertain work. Honor an explicit mode. LITE uses one work-and-check cycle. HARDCORE uses up to five.\n'
    '\n'
    'Each cycle, make a focused change or candidate and check it against the acceptance criteria. Use available tests, calculations, or source evidence. Reuse checks whose inputs are unchanged. Request focused tool output and retain the evidence needed to explain failures. Use broader checks when the change could affect related behavior.\n'
    '\n'
    'Stop when the deliverables are ready and the required checks pass. When a check fails, identify the cause and fix the remaining gap. If the same failure recurs, try a different approach. If that also stalls, a critical blocker remains, or the cycle limit is reached, return the usable result and say what remains. Check the current outcome before retrying a side effect.\n'
    '\n'
    '## 4. Report the result\n'
    '\n'
    'Return the deliverable or link, the relevant checks actually performed, and any material assumptions or open items. For edits, share file links or changed excerpts when useful. Give brief updates for meaningful changes, blockers, or host requirements. Keep action-by-action narration and repeated logs out of the answer. Honor the requested level of detail.\n'
    '\n'
    '## HARDCORE file repair\n'
    '\n'
    "Use this path when the acceptance criterion can be checked by running a project command and the repair has a named source file. Keep the verifier under the caller's control. Run it before asking for a patch. Exit zero finishes the task immediately.\n"
    '\n'
    '1. On failure, start a fresh model request with the spec, file name, a source window around the reported target line, and the last 20 lines of verifier output. Retain the previous error hash and retry count in the controller. Exclude prior chat turns.\n'
    '2. The worker returns one JSON object. `PATCH` includes an evidence-based diagnosis of at most 12 words and exact `file`, `search` and `replace` fields per edit. `ESCALATE` includes a short diagnosis. Reserve `DONE` for a passing verifier.\n'
    '3. Match each search against complete lines in the visible window. Require a unique match in the full target, validate every edit against the same snapshot, then apply them together. Reject overlapping edits, stale source, and edits to a different file.\n'
    '4. Rerun the same check after every write, including the last allowed attempt. If the error hash repeats, switch strategy and use the configured stronger model if available. Stop after three failed applied patches, an explicit escalation, or the model-call budget (default five). Report the last check and any outstanding change.'
)
_MARKER = "# LOOP ENGINEERING PROTOCOL "
_DEFAULT_ROUNDS = {"AUTO": 3, "LITE": 1, "HARDCORE": 5}
_MAX_DRAFT = 2000
_MAX_FEEDBACK = 400
_FOOTER = re.compile(
    r"(?:^|\r?\n)[ \t]*\[LOOP:[ \t]*(VERIFIED|PARTIAL|BLOCKED|UNVERIFIED)"
    r"[ \t]*\|[ \t]*CYCLES:[ \t]*(\d{1,9})[ \t]*\|[ \t]*OPEN:[ \t]*(\d{1,9})[ \t]*\]$",
    re.IGNORECASE | re.ASCII,
)


def _load_protocol() -> str:
    override = os.environ.get("LOOP_PROTOCOL_PATH")
    protocol = Path(override).read_text(encoding="utf-8-sig").strip() if override else _BUNDLED_PROTOCOL
    if not protocol:
        raise ValueError("LOOP_PROTOCOL_PATH must point to a nonempty protocol.")
    return protocol


PROTOCOL_TEXT = _load_protocol()
_PROTOCOL_START = PROTOCOL_TEXT.splitlines()[0]


def _mode(value: str | None) -> str:
    normalized = (value or "AUTO").strip().upper()
    return normalized if normalized in _DEFAULT_ROUNDS else "AUTO"


def build_header(mode: str = "AUTO", custom_rules: str = "") -> str:
    selected = _mode(mode)
    header = PROTOCOL_TEXT
    if selected != "AUTO":
        header += f"\n\nRequested mode is {selected}."
    if custom_rules.strip():
        header += f"\n\nAdditional task rules\n{custom_rules.strip()}"
    return header


get_system_prompt = build_header


def inject_loop_protocol(
    messages: list[dict], mode: str = "AUTO", custom_rules: str = ""
) -> list[dict]:
    """Add the protocol to a chat message list without changing the input."""
    header = build_header(mode, custom_rules)
    messages = list(messages or [])
    if not messages or messages[0].get("role") != "system":
        return [{"role": "system", "content": header}, *messages]
    first = messages[0]
    content = first.get("content") or ""
    if isinstance(first.get("content"), list):
        content = first["content"]
        if any(isinstance(block, dict) and _has_protocol(block.get("text")) for block in content):
            return messages
        content = [{"type": "text", "text": header}, *content]
    else:
        if _has_protocol(content):
            return messages
        content = f"{header}\n\n{content}" if content else header
    return [{**first, "content": content}, *messages[1:]]


def _has_protocol(text: object) -> bool:
    return isinstance(text, str) and text.startswith((_MARKER, _PROTOCOL_START))


def wrap_prompt(user_prompt: str, mode: str = "AUTO", custom_rules: str = "") -> str:
    """Build one prompt for a client with no separate system input."""
    return f"{build_header(mode, custom_rules)}\n\n---\nTask\n{user_prompt}"


def verify_response_tag(response_text: str) -> dict:
    """Read a legacy trailing footer as a claim from the author."""
    match = _FOOTER.search((response_text or "").rstrip())
    if match is None:
        return {"status": "MISSING", "claimed_verified": False, "cycles": 0, "open": -1}
    status, cycles, open_items = match.groups()
    status, cycles, open_items = status.upper(), int(cycles), int(open_items)
    return {
        "status": status,
        "claimed_verified": status == "VERIFIED" and open_items == 0,
        "cycles": cycles,
        "open": open_items,
    }


def strip_tag(response_text: str) -> str:
    return _FOOTER.sub("", (response_text or "").rstrip()).rstrip()


def estimate_tokens(text: str) -> int:
    """Estimate roughly one token per four characters."""
    return (len(text or "") + 3) // 4


def loop_until_verified(
    llm: Callable[..., str],
    user_prompt: str,
    mode: str = "AUTO",
    custom_rules: str = "",
    max_rounds: int | None = None,
    system_prompt: str = "",
    *,
    verify: Callable[[str], dict] | None = None,
    max_output_tokens: int | None = None,
) -> dict:
    """Generate one candidate per round and let the caller's verifier decide.

    LITE always runs one round. max_rounds overrides the default in AUTO or HARDCORE.
    """
    selected = _mode(mode)
    limit = _DEFAULT_ROUNDS[selected] if max_rounds is None else max_rounds
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("max_rounds must be an integer from 1 to 5.")
    if selected == "LITE":
        limit = 1
    if max_output_tokens is not None and (type(max_output_tokens) is not int or max_output_tokens < 1):
        raise ValueError("max_output_tokens must be a positive integer.")

    candidate_rules = (
        "Return only the complete candidate in the requested format. "
        "Use check feedback to revise and keep the output as short as the task allows."
    )
    system = "\n\n".join(part for part in (candidate_rules, system_prompt.strip(), custom_rules.strip()) if part)
    base = [{"role": "system", "content": system}, {"role": "user", "content": user_prompt}]
    retry_context = []
    last_failure = None
    repeats = 0
    state, reason, feedback = "PARTIAL", "round_limit", ""

    for rounds in range(1, limit + 1):
        messages = [message.copy() for message in base + retry_context]
        candidate = llm(messages) if max_output_tokens is None else llm(messages, max_output_tokens=max_output_tokens)
        if not isinstance(candidate, str):
            raise TypeError("The model adapter must return a string.")
        if verify is None:
            state, reason = "UNVERIFIED", "no_verifier"
            break

        verdict = verify(candidate)
        if not isinstance(verdict, dict) or verdict.get("status") not in ("pass", "retry", "blocked"):
            raise ValueError("The verifier must return status pass, retry, or blocked.")
        check_status = verdict["status"]
        note = verdict.get("feedback")
        if note is None:
            note = ""
        if not isinstance(note, str) or (check_status != "pass" and not note.strip()):
            raise ValueError("The verifier must provide short feedback for retry or blocked.")
        note = note.strip()
        feedback = note[:_MAX_FEEDBACK]
        if check_status == "pass":
            state, reason = "VERIFIED", "check_passed"
            break
        if check_status == "blocked":
            state, reason = "BLOCKED", "check_blocked"
            break

        repeats = repeats + 1 if note == last_failure else 1
        last_failure = note
        if repeats == 3:
            reason = "no_progress"
            break
        if rounds == limit:
            break

        instruction = "Try a different approach." if repeats == 2 else "Revise the candidate."
        draft = candidate if len(candidate) <= _MAX_DRAFT and candidate.strip() else "[Previous candidate omitted.]"
        retry_context = [
            {"role": "assistant", "content": draft},
            {"role": "user",
             "content": f"{instruction} Return the complete revised candidate.\nFailed check\n{feedback}"},
        ]

    return {
        "text": candidate,
        "status": {"status": state, "verified": state == "VERIFIED", "reason": reason, "feedback": feedback},
        "rounds": rounds,
    }
