/** Loop Engineering prompt adapters and a bounded, verifier-driven loop. */

const BUNDLED_PROTOCOL = [
  "# LOOP ENGINEERING PROTOCOL v2.5",
  "",
  "## 1. Set the goal",
  "",
  "Identify each requested deliverable and the checks that would show it is ready. Resolve routine gaps with safe, reversible assumptions. Ask a short question when missing information or permission prevents meaningful progress. Work within the user's scope and the host's permissions.",
  "",
  "## 2. Set priorities",
  "",
  "Fix blockers for the requested outcome first. Then complete the remaining work in dependency order, including requested features.",
  "",
  "## 3. Work and check",
  "",
  "In AUTO, use LITE for simple work and HARDCORE for complex or uncertain work. Honor an explicit mode. LITE uses one work-and-check cycle. HARDCORE uses up to five.",
  "",
  "Each cycle, make a focused change or candidate and check it against the acceptance criteria. Use available tests, calculations, or source evidence. Reuse checks whose inputs are unchanged. Request focused tool output and retain the evidence needed to explain failures. Use broader checks when the change could affect related behavior.",
  "",
  "Stop when the deliverables are ready and the required checks pass. When a check fails, identify the cause and fix the remaining gap. If the same failure recurs, try a different approach. If that also stalls, a critical blocker remains, or the cycle limit is reached, return the usable result and say what remains. Check the current outcome before retrying a side effect.",
  "",
  "## 4. Report the result",
  "",
  "Return the deliverable or link, the relevant checks actually performed, and any material assumptions or open items. For edits, share file links or changed excerpts when useful. Give brief updates for meaningful changes, blockers, or host requirements. Keep action-by-action narration and repeated logs out of the answer. Honor the requested level of detail.",
  "",
  "## HARDCORE file repair",
  "",
  "Use this path when the acceptance criterion can be checked by running a project command and the repair has a named source file. Keep the verifier under the caller's control. Run it before asking for a patch. Exit zero finishes the task immediately.",
  "",
  "1. On failure, start a fresh model request with the spec, file name, a source window around the reported target line, and the last 20 lines of verifier output. Retain the previous error hash and retry count in the controller. Exclude prior chat turns.",
  "2. The worker returns one JSON object. `PATCH` includes an evidence-based diagnosis of at most 12 words and exact `file`, `search` and `replace` fields per edit. `ESCALATE` includes a short diagnosis. Reserve `DONE` for a passing verifier.",
  "3. Match each search against complete lines in the visible window. Require a unique match in the full target, validate every edit against the same snapshot, then apply them together. Reject overlapping edits, stale source, and edits to a different file.",
  "4. Rerun the same check after every write, including the last allowed attempt. If the error hash repeats, switch strategy and use the configured stronger model if available. Stop after three failed applied patches, an explicit escalation, or the model-call budget (default five). Report the last check and any outstanding change."
].join("\n");
const override = typeof process !== "undefined" && process.versions?.node
  ? process.env.LOOP_PROTOCOL_PATH
  : undefined;
export const PROTOCOL_TEXT = override
  ? (await (await import("node:fs/promises")).readFile(override, "utf8")).trim()
  : BUNDLED_PROTOCOL;
if (!PROTOCOL_TEXT) {
  throw new Error("LOOP_PROTOCOL_PATH must point to a nonempty protocol.");
}

const MARKER = "# LOOP ENGINEERING PROTOCOL ";
const PROTOCOL_START = PROTOCOL_TEXT.split(/\r?\n/, 1)[0];
const DEFAULT_ROUNDS = new Map([["AUTO", 3], ["LITE", 1], ["HARDCORE", 5]]);
const MAX_DRAFT = 2000;
const MAX_FEEDBACK = 400;
const FOOTER = /(?:^|\r?\n)[ \t]*\[LOOP:[ \t]*(VERIFIED|PARTIAL|BLOCKED|UNVERIFIED)[ \t]*\|[ \t]*CYCLES:[ \t]*(\d{1,9})[ \t]*\|[ \t]*OPEN:[ \t]*(\d{1,9})[ \t]*\]$/i;

function normalizeMode(mode) {
  const normalized = String(mode ?? "AUTO").trim().toUpperCase();
  return DEFAULT_ROUNDS.has(normalized) ? normalized : "AUTO";
}

export function buildHeader(mode = "AUTO", customRules = "") {
  const selected = normalizeMode(mode);
  let header = PROTOCOL_TEXT;
  if (selected !== "AUTO") {
    header += "\n\nRequested mode is " + selected + ".";
  }
  const rules = (customRules ?? "").trim();
  if (rules) {
    header += "\n\nAdditional task rules\n" + rules;
  }
  return header;
}

export const getSystemPrompt = buildHeader;

function hasProtocol(text) {
  return typeof text === "string" && (text.startsWith(MARKER) || text.startsWith(PROTOCOL_START));
}

/** Add the protocol to a chat message list without changing the input. */
export function injectLoopProtocol(messages = [], { mode = "AUTO", customRules = "" } = {}) {
  const header = buildHeader(mode, customRules);
  const [first, ...rest] = messages ?? [];
  if (first?.role !== "system") {
    return [{ role: "system", content: header }, ...(messages ?? [])];
  }
  let content = first.content ?? "";
  if (Array.isArray(content)) {
    if (content.some((block) => hasProtocol(block?.text))) {
      return [first, ...rest];
    }
    content = [{ type: "text", text: header }, ...content];
  } else {
    if (hasProtocol(content)) {
      return [first, ...rest];
    }
    content = content ? header + "\n\n" + content : header;
  }
  return [{ ...first, content }, ...rest];
}

/** Build one prompt for a client with no separate system input. */
export function wrapPrompt(userPrompt, mode = "AUTO", customRules = "") {
  return buildHeader(mode, customRules) + "\n\n---\nTask\n" + userPrompt;
}

/** Read a legacy trailing footer as a claim from the author. */
export function verifyResponseTag(responseText = "") {
  const match = FOOTER.exec((responseText ?? "").trimEnd());
  if (!match) {
    return { status: "MISSING", claimedVerified: false, cycles: 0, open: -1 };
  }
  const status = match[1].toUpperCase();
  const cycles = Number(match[2]);
  const open = Number(match[3]);
  return { status, claimedVerified: status === "VERIFIED" && open === 0, cycles, open };
}

export function stripTag(responseText = "") {
  return (responseText ?? "").trimEnd().replace(FOOTER, "").trimEnd();
}

/** Estimate roughly one token per four characters. */
export function estimateTokens(text = "") {
  return Math.ceil((text ?? "").length / 4);
}

/** Generate one candidate per round. LITE always runs one round.
 * Use maxRounds to override the default in AUTO or HARDCORE.
 */
export async function loopUntilVerified(llm, userPrompt, {
  mode = "AUTO", customRules = "", maxRounds, systemPrompt = "", verify, maxOutputTokens,
} = {}) {
  const selected = normalizeMode(mode);
  let limit = maxRounds ?? DEFAULT_ROUNDS.get(selected);
  if (!Number.isInteger(limit) || limit < 1 || limit > 5) {
    throw new RangeError("maxRounds must be an integer from 1 to 5.");
  }
  if (selected === "LITE") {
    limit = 1;
  }
  if (maxOutputTokens != null && (!Number.isSafeInteger(maxOutputTokens) || maxOutputTokens < 1)) {
    throw new RangeError("maxOutputTokens must be a positive integer.");
  }

  const candidateRules = "Return only the complete candidate in the requested format. " +
    "Use check feedback to revise and keep the output as short as the task allows.";
  const system = [candidateRules, systemPrompt.trim(), (customRules ?? "").trim()].filter(Boolean).join("\n\n");
  const base = [{ role: "system", content: system }, { role: "user", content: userPrompt }];
  let retryContext = [];
  let lastFailure;
  let repeats = 0;
  let rounds = 0;
  let candidate = "";
  let status = "PARTIAL";
  let reason = "round_limit";
  let feedback = "";

  while (rounds < limit) {
    rounds += 1;
    const messages = [...base, ...retryContext].map((message) => ({ ...message }));
    candidate = maxOutputTokens == null ? await llm(messages) : await llm(messages, { maxOutputTokens });
    if (typeof candidate !== "string") {
      throw new TypeError("The model adapter must return a string.");
    }
    if (verify == null) {
      status = "UNVERIFIED";
      reason = "no_verifier";
      break;
    }

    const verdict = await verify(candidate);
    if (!["pass", "retry", "blocked"].includes(verdict?.status)) {
      throw new TypeError("The verifier must return status pass, retry, or blocked.");
    }
    const checkStatus = verdict.status;
    const supplied = verdict.feedback ?? "";
    if (typeof supplied !== "string" || (checkStatus !== "pass" && !supplied.trim())) {
      throw new TypeError("The verifier must provide short feedback for retry or blocked.");
    }
    const note = supplied.trim();
    feedback = Array.from(note).slice(0, MAX_FEEDBACK).join("");
    if (checkStatus === "pass") {
      status = "VERIFIED";
      reason = "check_passed";
      break;
    }
    if (checkStatus === "blocked") {
      status = "BLOCKED";
      reason = "check_blocked";
      break;
    }

    repeats = note === lastFailure ? repeats + 1 : 1;
    lastFailure = note;
    if (repeats === 3) {
      reason = "no_progress";
      break;
    }
    if (rounds === limit) {
      break;
    }

    const instruction = repeats === 2 ? "Try a different approach." : "Revise the candidate.";
    const draft = candidate.length <= MAX_DRAFT && candidate.trim() ? candidate : "[Previous candidate omitted.]";
    retryContext = [
      { role: "assistant", content: draft },
      { role: "user", content: instruction + " Return the complete revised candidate.\nFailed check\n" + feedback },
    ];
  }

  return {
    text: candidate,
    status: { status, verified: status === "VERIFIED", reason, feedback },
    rounds,
  };
}
