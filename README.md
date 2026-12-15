# Loop Engineering v2.5

Loop Engineering helps an AI work through a task, check the result, and revise when a check fails. It keeps progress updates brief and returns the result, relevant verification, and any open items.

[![Verification loop. Set a goal, make a focused change, and check the result. Use the evidence to revise when another attempt is warranted, then report the outcome.](assets/readme/verification-loop.png)](LOOP_PROTOCOL.md)

<details>
<summary>See what happens when a check fails</summary>

1. The sample task asks the model to add 2, 3, and 7. The first answer is `11`.
2. The verifier expects `12`, so it requests a retry and passes that feedback to the model.
3. The next answer is `12`. The verifier accepts it and the runner returns `VERIFIED`.

See the [Python example](#python) or [JavaScript example](#javascript).

</details>

## Install locally in Codex

Add this GitHub repository as a plugin marketplace. If you're installing from a ZIP, use the absolute path of the extracted folder as the marketplace source.

```text
codex plugin marketplace add konkanshenonikk-lab/RVELoop
codex plugin add loop-engineering@loop-engineering-local
```

Open a new Codex session, run `/skills`, and select **Loop Engineering** for your task. The private account release is also available from the plugin directory in Codex and ChatGPT.

## Install locally in Claude Code

Use the same GitHub repository or extracted folder as the marketplace source.

```text
claude plugin marketplace add konkanshenonikk-lab/RVELoop
claude plugin install loop-engineering@loop-engineering-local
```

Open a new session and run `/loop-engineering:loop-engineering <task>`. For one session, you can load the folder with `claude --plugin-dir "/absolute/path/to/loop-engineering"`.

For a project setup, copy [AGENTS.md](AGENTS.md) for Codex or [CLAUDE.md](project-instructions/CLAUDE.md) for Claude Code. Put that file and `LOOP_PROTOCOL.md` at the project root.

## Use it in other agents

Run this command from the project where you want to use Loop Engineering. The installer fetches the skill directly from GitHub and sets it up for OpenCode. It requires Node.js 22.20 or later.

```bash
npx skills add konkanshenonikk-lab/RVELoop --skill loop-engineering -a opencode
```

Replace `opencode` with `gemini-cli` or `github-copilot`, or omit `-a opencode` to choose another agent. [Supported agents](https://github.com/vercel-labs/skills/blob/main/docs/agents.md)

In OpenCode, use `@loop-engineering` in your prompt to load the skill.

Agents that read an `AGENTS.md` file can use the included file alongside `LOOP_PROTOCOL.md`. For Cursor, use the protocol as a project rule. The `.cursorrules` file is included for setups that read it.

The protocol defaults to **AUTO**. It uses one work-and-check cycle for simple tasks and up to five for complex tasks. You can ask for **LITE** or **HARDCORE** explicitly. The cycle runs inside the active task.

## Repair a source file in HARDCORE mode

In Codex, Claude Code or OpenCode with the skill installed, try this with your own source file and existing check.

> Use Loop Engineering in HARDCORE mode. Fix the total in `src/calculator.py`. Run `python -m unittest discover -s tests` before and after each edit.

The [bundled controller](skills/loop-engineering/scripts/rve_kernel.py) can also run independently with Python 3.10+. Install it from the repository with `python -m pip install .`, then run this command **from the project you want to fix**. Use a trusted verifier that actually checks the stated requirement, runs fresh code and exits zero on success.

```text
rveloop --target src/calculator.py --spec "The total includes every item" --endpoint http://localhost:8000/v1/chat/completions --model YOUR_MODEL_ID -- python -m unittest discover -s tests
```

Supply the model ID from your server. For an authenticated endpoint, set `RVELOOP_API_KEY` in your environment. The configured endpoint receives the spec, a source window and the verifier excerpt. An agent or adapter that manages its own model can use `--stdio` in place of `--endpoint` and `--model`. Each request is one JSON line containing `model` and `messages`. Reply with one raw JSON decision on a line. A worker can return an edit such as this one.

```json
{"action":"PATCH","diagnosis":"The slice skips the last item.","edits":[{"file":"src/calculator.py","search":"def total(items):\n    values = items[:-1]\n    return sum(values)","replace":"def total(items):\n    return sum(items)"}]}
```

The controller runs the verifier first. On failure it sends a fresh snapshot with up to 30 lines on either side of the reported target line and up to 20 diagnostic lines. Use `--line N` to supply a fallback when the verifier gives no target location. An exact search must cover 3–10 complete lines, or the entire file if it has one or two lines. For an empty file, supply a single edit with `"search": ""` and one to ten replacement lines. Every edit in the reply must match before the controller writes the file.

The endpoint adapter requests JSON output, temperature zero and an 800-token output cap. Use `--prefill` only with endpoints that accept an assistant prefix, `--no-json-mode` for servers without JSON mode, and `--max-tokens N` to change the output limit. Strict local validation applies in every mode. `--strong-model ID` selects another model on the same endpoint when the verifier repeats an error.

A passing baseline costs zero model calls. A passing check after a patch returns `{"action":"DONE"}` and exit code 0. Three failed applied patches or the call limit (default five, adjustable with `--rounds`) end in `ESCALATE` and exit code 1. Applied edits stay in the working tree for review.

## Run the loop from your app

Open the repository or extracted package folder. For Python 3.10 or later, run `python -m pip install .`. For JavaScript, import the included ES module in Node.js 18 or later or a browser that supports modern ES modules.

Give the runner two callbacks. The model adapter takes chat messages and returns candidate text. The verifier checks the candidate against a real acceptance criterion and returns one of these results.

| Verifier result | What the runner does |
| --- | --- |
| `{"status": "pass"}` | Return `VERIFIED`. |
| `{"status": "retry", "feedback": "Short failed check"}` | Revise within the round limit. Try a different approach when the same check fails twice. |
| `{"status": "blocked", "feedback": "Missing prerequisite"}` | Return `BLOCKED` and the feedback. |

The SDK defaults to three rounds in AUTO and five in HARDCORE. In those modes, set `max_rounds` or `maxRounds` to an integer from one to five to override the default. LITE always runs one round, even if you supply a higher valid limit. The runner returns `PARTIAL` at the limit or when the same failure persists after an alternate approach. Without a verifier, it makes one call and returns `UNVERIFIED`.

### Python

```python
from loop_plugin import loop_until_verified


def check_total(answer):
    if answer.strip() == "12":
        return {"status": "pass"}
    return {"status": "retry", "feedback": "The total must be exactly 12."}


# Replace this sample adapter with your model call.
answers = iter(["11", "12"])
result = loop_until_verified(
    lambda messages: next(answers),
    "Add 2, 3 and 7. Return just the integer.",
    verify=check_total,
)
print(result["text"])              # 12
print(result["status"]["status"])  # VERIFIED
```

### JavaScript

```js
import { loopUntilVerified } from "./loop_plugin.js";

const answers = ["11", "12"];
const result = await loopUntilVerified(
  async (messages) => answers.shift(),
  "Add 2, 3 and 7. Return just the integer.",
  {
    verify: (answer) => answer.trim() === "12"
      ? { status: "pass" }
      : { status: "retry", feedback: "The total must be exactly 12." },
  },
);
console.log(result.text, result.status.status); // 12 VERIFIED
```

The result contains the last candidate, the number of calls in `rounds`, and a `status` object with `status`, `verified`, `reason`, and `feedback`. Adapter and checker errors propagate to the app.

Each request uses short candidate instructions. A retry carries the original task, up to 400 characters of check feedback, and the latest candidate if it fits within 2,000 characters. A short assistant message preserves turn order when the candidate is blank or too long. Earlier attempts stay out of retry prompts. To enforce a per-call generation cap, set `max_output_tokens` in Python or `maxOutputTokens` in JavaScript and forward it from your adapter to the model provider’s output-limit setting. The Python adapter receives it as a keyword argument. The JavaScript adapter receives it in the second argument, `{ maxOutputTokens }`. Provider usage also depends on its input, reasoning, and caching rules.

For prompt-only use, call `get_system_prompt` / `getSystemPrompt`, `inject_loop_protocol` / `injectLoopProtocol`, or `wrap_prompt` / `wrapPrompt`. An application can set `LOOP_PROTOCOL_PATH` in Python or Node to use a custom protocol for those helpers. `verify_response_tag` / `verifyResponseTag` reads legacy footers as claims. The SDK uses the verifier callback to decide whether a check passed.

## Connect over MCP

Install from the repository or extracted folder with `python -m pip install ".[mcp]"`. Add `loop-protocol-mcp` as a stdio server in your MCP client. You can also use a Python executable with the package installed and arguments `-m mcp_server`.

Use the `loop_engineering_system_prompt` prompt, the `loop://protocol` resource, or the `get_loop_protocol` tool. The `verify_loop_status` tool reads legacy footer claims. The connected client applies the protocol using its own model and tools.

## Tests

Run from the repository root. On Python 3.10, first run `python -m pip install tomli` for the layout check.

```text
python -m unittest discover -s tests -v
python tests/check_plugin_layout.py -v
npm test
```

GitHub Actions builds the Python distributions, checks the npm tarball, and tests the installed MCP command over stdio. The Ubuntu job uses Python 3.10 with MCP pinned to `2.0.0`. The Windows job uses Python 3.14 and lets pip select the latest compatible MCP release allowed by the package’s `[mcp]` extra.

## License

Loop Engineering is licensed under the Apache License, Version 2.0. [Full license text](LICENSE)
