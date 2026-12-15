import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  PROTOCOL_TEXT, getSystemPrompt, injectLoopProtocol, loopUntilVerified,
  stripTag, verifyResponseTag, wrapPrompt,
} from "../loop_plugin.js";

test("bundled instructions match the shipped protocol", () => {
  const protocol = readFileSync(new URL("../LOOP_PROTOCOL.md", import.meta.url), "utf8");
  assert.equal(PROTOCOL_TEXT, protocol.trim().replaceAll("\r\n", "\n"));
});

const claim = "11\n[LOOP: VERIFIED | CYCLES: 1 | OPEN: 0]";
const prompt = "Add 2, 3 and 7.";

test("a footer is a claim and no verifier uses one round", async () => {
  const result = await loopUntilVerified(() => claim, prompt);

  assert.equal(result.status.status, "UNVERIFIED");
  assert.equal(result.rounds, 1);
  assert.equal(result.status.verified, false);
  assert.equal(verifyResponseTag(claim).claimedVerified, true);
  assert.equal(verifyResponseTag(claim + "\nMore text").status, "MISSING");
  assert.equal(stripTag(claim), "11");
});

test("a real check requests revision and accepts the fix", async () => {
  const calls = [];
  const answers = [claim, "12"];
  const result = await loopUntilVerified(async (messages, options) => {
    assert.equal(options.maxOutputTokens, 48);
    calls.push(messages);
    return answers.shift();
  }, prompt, {
    verify: async (text) => text === "12" ? { status: "pass" } :
      { status: "retry", feedback: "Expected exact total 12." },
    maxOutputTokens: 48,
  });

  assert.equal(result.status.verified, true);
  assert.equal(result.text, "12");
  assert.equal(result.rounds, 2);
  assert.deepEqual(calls.map((messages) => messages.length), [2, 4]);
  assert.match(calls[1].at(-1).content, /Expected exact total 12/);
});

test("stalled loop tries an alternate and keeps retry context short", async () => {
  const calls = [];
  const draft = "oversized candidate ".repeat(400);
  const result = await loopUntilVerified((messages) => {
    calls.push(messages);
    return draft;
  }, prompt, {
    mode: "HARDCORE",
    verify: () => ({ status: "retry", feedback: "Check failed " + "!".repeat(800) }),
  });

  assert.equal(result.status.status, "PARTIAL");
  assert.equal(result.status.reason, "no_progress");
  assert.equal(result.rounds, 3);
  for (const messages of calls.slice(1)) {
    assert.deepEqual(messages.map(({ role }) => role), ["system", "user", "assistant", "user"]);
    assert.ok(messages[2].content.trim());
  }
  assert.match(calls.at(-1).at(-1).content, /different approach/);
  assert.ok(!calls.at(-1).some(({ content }) => content === draft));
  assert.equal(result.status.feedback.length, 400);
});

test("an empty candidate preserves turn order on retry", async () => {
  const calls = [];
  const result = await loopUntilVerified((messages) => {
    calls.push(messages);
    return calls.length === 1 ? "" : "12";
  }, prompt, {
    verify: (text) => text ? { status: "pass" } : { status: "retry", feedback: "Return the total." },
  });
  assert.equal(result.status.verified, true);
  assert.deepEqual(calls[1].map(({ role }) => role), ["system", "user", "assistant", "user"]);
  assert.ok(calls[1][2].content.trim());
  assert.match(calls[1][3].content, /Return the total/);
});

test("null custom rules are treated as omitted", async () => {
  assert.equal(getSystemPrompt("AUTO", null), getSystemPrompt());
  assert.equal(wrapPrompt(prompt, "AUTO", null), wrapPrompt(prompt));
  assert.deepEqual(injectLoopProtocol([], { customRules: null }), injectLoopProtocol());
  const result = await loopUntilVerified((messages) => {
    assert.doesNotMatch(messages[0].content, /null|Additional task rules/);
    return "12";
  }, prompt, { customRules: null });
  assert.equal(result.text, "12");
});

test("a blocked check stops immediately", async () => {
  const result = await loopUntilVerified(() => "Can you provide the input?", prompt, {
    verify: () => ({ status: "blocked", feedback: "Need source values." }),
  });

  assert.equal(result.status.status, "BLOCKED");
  assert.equal(result.status.feedback, "Need source values.");
  assert.equal(result.rounds, 1);
});

test("round limits and invalid options", async () => {
  for (const [options, limit] of [
    [{ mode: "LITE" }, 1], [{ mode: "LITE", maxRounds: 3 }, 1], [{ maxRounds: 2 }, 2],
  ]) {
    const candidates = ["10", "11"];
    const result = await loopUntilVerified(() => candidates.shift(), prompt, {
      verify: (text) => ({ status: "retry", feedback: "Check " + text }), ...options,
    });
    assert.equal(result.status.status, "PARTIAL");
    assert.equal(result.status.reason, "round_limit");
    assert.equal(result.rounds, limit);
  }
  await assert.rejects(loopUntilVerified(() => "12", prompt, { maxRounds: 0 }), RangeError);
  await assert.rejects(loopUntilVerified(() => "12", prompt, {
    verify: () => ({ status: "retry" }),
  }), TypeError);
});

test("prompt adapters preserve existing provider instructions", () => {
  const block = { type: "text", text: "Original provider instruction." };
  const source = [{ role: "system", content: [block] }, { role: "user", content: prompt }];

  const adapted = injectLoopProtocol(source, { mode: "LITE" });

  assert.deepEqual(source[0].content, [block]);
  assert.deepEqual(adapted[0].content[1], block);
  assert.deepEqual(injectLoopProtocol(adapted, { mode: "LITE" }), adapted);
  assert.ok(adapted[0].content[0].text.startsWith(PROTOCOL_TEXT));
  assert.match(getSystemPrompt("LITE"), /Requested mode is LITE/);
  assert.ok(wrapPrompt(prompt).endsWith(prompt));
});
