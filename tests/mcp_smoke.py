import asyncio
import json
import site
import sys
from importlib.metadata import distribution, version
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess


async def check_server():
    assert sys.prefix != sys.base_prefix, "Run this check in a virtual environment."
    assert not site.ENABLE_USER_SITE, "The test environment must exclude user site packages."
    package = distribution("loop-engineering-plugin")
    assert package.metadata["License-Expression"] == "Apache-2.0"
    assert any(
        file.name == "LICENSE" and package.locate_file(file).is_file()
        for file in package.files or []
    ), "The installed package is missing LICENSE."

    name = "loop-protocol-mcp.exe" if sys.platform == "win32" else "loop-protocol-mcp"
    executable = Path(sys.executable).with_name(name)
    repair = executable.with_name("rveloop" + executable.suffix)
    with TemporaryDirectory() as example:
        target = Path(example) / "answer.txt"
        target.write_bytes(b"11")
        decision = {"action": "PATCH", "diagnosis": "Total is one short.",
                    "edits": [{"file": "answer.txt", "search": "11", "replace": "12"}]}
        cli = subprocess.run(
            [str(repair), "--stdio", "--target", target.name, "--spec", "Return twelve", "--",
             sys.executable, "-c", "assert open('answer.txt').read() == '12'"],
            cwd=example, text=True, input=json.dumps(decision) + "\n", capture_output=True, timeout=20,
        )
        assert cli.returncode == 0, cli.stderr
        first, last = map(json.loads, cli.stdout.splitlines())
        assert len(first["messages"]) == 2 and last == {"action": "DONE"}
        assert target.read_bytes() == b"12"
    process = await asyncio.create_subprocess_exec(
        str(executable), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    request_id = 0

    async def send(message):
        line = (json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode()
        process.stdin.write(line)
        await process.stdin.drain()

    async def receive(expected_id):
        while line := await process.stdout.readline():
            message = json.loads(line)
            if message.get("id") == expected_id:
                assert "error" not in message, message
                return message["result"]
        raise RuntimeError(f"MCP server exited before response {expected_id}")

    async def request(method, params=None):
        nonlocal request_id
        request_id += 1
        await send({"id": request_id, "method": method, "params": params or {}})
        return await asyncio.wait_for(receive(request_id), timeout=20)

    try:
        info = await request("initialize", {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "LoopChat smoke test", "version": "1"},
        })
        assert info["serverInfo"]["name"] == "Loop Engineering", info
        assert info["serverInfo"]["version"] == package.version, info
        await send({"method": "notifications/initialized"})

        tools = await request("tools/list")
        assert {tool["name"] for tool in tools["tools"]} == {"get_loop_protocol", "verify_loop_status"}
        rules = await request("tools/call", {"name": "get_loop_protocol", "arguments": {"mode": "lite"}})
        assert not rules.get("isError"), rules
        assert "Requested mode is LITE." in rules["content"][0]["text"]
        response = await request("tools/call", {
            "name": "verify_loop_status",
            "arguments": {"response_text": "[LOOP: VERIFIED | CYCLES: 2 | OPEN: 0]"},
        })
        assert not response.get("isError"), response
        claim = response.get("structuredContent") or json.loads(response["content"][0]["text"])
        assert claim == {"status": "VERIFIED", "claimed_verified": True, "cycles": 2, "open": 0}, claim

        prompts = await request("prompts/list")
        assert [prompt["name"] for prompt in prompts["prompts"]] == ["loop_engineering_system_prompt"]
        prompt = await request("prompts/get", {
            "name": "loop_engineering_system_prompt", "arguments": {"mode": "HARDCORE"},
        })
        assert "Requested mode is HARDCORE." in prompt["messages"][0]["content"]["text"]
        resources = await request("resources/list")
        assert [resource["uri"] for resource in resources["resources"]] == ["loop://protocol"]
        resource = await request("resources/read", {"uri": "loop://protocol"})
        assert resource["contents"][0]["text"].startswith("# LOOP ENGINEERING PROTOCOL")
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()

    assert process.returncode == 0, process.returncode
    print(f"MCP {version('mcp')}: installed command, both tools, prompt, and resource passed.")


if __name__ == "__main__":
    asyncio.run(check_server())
