---
name: loop-engineering
description: Use when the user asks to solve a problem iteratively, keep going until checks pass, repair a file against a failing command, or work through a multi-step task with minimal updates.
---

# LOOP ENGINEERING PROTOCOL v2.5

## 1. Set the goal

Identify each requested deliverable and the checks that would show it is ready. Resolve routine gaps with safe, reversible assumptions. Ask a short question when missing information or permission prevents meaningful progress. Work within the user's scope and the host's permissions.

## 2. Set priorities

Fix blockers for the requested outcome first. Then complete the remaining work in dependency order, including requested features.

## 3. Work and check

In AUTO, use LITE for simple work and HARDCORE for complex or uncertain work. Honor an explicit mode. LITE uses one work-and-check cycle. HARDCORE uses up to five.

Each cycle, make a focused change or candidate and check it against the acceptance criteria. Use available tests, calculations, or source evidence. Reuse checks whose inputs are unchanged. Request focused tool output and retain the evidence needed to explain failures. Use broader checks when the change could affect related behavior.

Stop when the deliverables are ready and the required checks pass. When a check fails, identify the cause and fix the remaining gap. If the same failure recurs, try a different approach. If that also stalls, a critical blocker remains, or the cycle limit is reached, return the usable result and say what remains. Check the current outcome before retrying a side effect.

## 4. Report the result

Return the deliverable or link, the relevant checks actually performed, and any material assumptions or open items. For edits, share file links or changed excerpts when useful. Give brief updates for meaningful changes, blockers, or host requirements. Keep action-by-action narration and repeated logs out of the answer. Honor the requested level of detail.

## HARDCORE file repair

Use this path when the acceptance criterion can be checked by running a project command and the repair has a named source file. Keep the verifier under the caller's control. Run it before asking for a patch. Exit zero finishes the task immediately.

1. On failure, start a fresh model request with the spec, file name, a source window around the reported target line, and the last 20 lines of verifier output. Retain the previous error hash and retry count in the controller. Exclude prior chat turns.
2. The worker returns one JSON object. `PATCH` includes an evidence-based diagnosis of at most 12 words and exact `file`, `search` and `replace` fields per edit. `ESCALATE` includes a short diagnosis. Reserve `DONE` for a passing verifier.
3. Match each search against complete lines in the visible window. Require a unique match in the full target, validate every edit against the same snapshot, then apply them together. Reject overlapping edits, stale source, and edits to a different file.
4. Rerun the same check after every write, including the last allowed attempt. If the error hash repeats, switch strategy and use the configured stronger model if available. Stop after three failed applied patches, an explicit escalation, or the model-call budget (default five). Report the last check and any outstanding change.

### Running the bundled controller

For a single-file HARDCORE repair, use [the Python controller](scripts/rve_kernel.py) with Python 3.10 or later. Resolve the script relative to this installed skill. Run it from the user's project directory so file names and the verifier resolve there.

For an empty target, send a single edit with an empty `search` and one to ten replacement lines.

- With an active agent that can exchange lines with a process, start `python "<skill-directory>/scripts/rve_kernel.py" --stdio --target src/calculator.py --spec "Return the sum" -- python -m unittest discover -s tests`. Substitute the task's actual file, spec and check. On each request read the system instruction and user snapshot in `messages`, then write exactly one JSON decision followed by a newline. Final output is `{"action":"DONE"}` or `{"action":"ESCALATE","diagnosis":"..."}`.
- With a user-configured chat completions endpoint, replace `--stdio` with `--endpoint <full-url> --model <model-id>`. The controller sends it the spec, source window and diagnostic excerpt. Use `RVELOOP_API_KEY` if the endpoint needs credentials.
- If the host only offers one-shot tools, carry out the four steps above with its read, edit and check tools. Preserve the same bounds, surface the actual verifier result, and never claim a fresh model context unless the host supplied one.
