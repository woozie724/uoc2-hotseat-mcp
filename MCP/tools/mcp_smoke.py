"""Tiny MCP stdio client used to verify the server against the live game."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".runtime" / "python3146" / "python.exe"


class Client:
    def __init__(self, seat: str, auto_launch: bool) -> None:
        cmd = [str(PYTHON), str(ROOT / "run_mcp.py"), "--seat", seat]
        if auto_launch:
            cmd.append("--auto-launch")
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self.counter = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self.counter += 1
        message = {"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params or {}}
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"server closed stdout; rc={self.proc.poll()} stderr={stderr}")
        return json.loads(line)

    def initialize(self) -> dict:
        result = self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "uoc2-mcp-smoke", "version": "0.1.0"},
            },
        )
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()
        return result

    def close(self) -> tuple[int, str]:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            rc = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            rc = self.proc.wait(timeout=5)
        stderr = self.proc.stderr.read() if self.proc.stderr else ""
        return rc, stderr


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--seat", default="axis")
    parser.add_argument("--auto-launch", action="store_true")
    parser.add_argument("--list-tools", action="store_true")
    parser.add_argument("--call")
    parser.add_argument("--arguments", default="{}")
    parser.add_argument("--arguments-file")
    parser.add_argument("--summary", action="store_true", help="Print compact top-level shape instead of full data.")
    parser.add_argument("--data-only", action="store_true")
    args = parser.parse_args()
    client = Client(args.seat, args.auto_launch)
    try:
        init = client.initialize()
        if not args.data_only:
            print("INIT", json.dumps(init, ensure_ascii=False)[:1000])
        if args.list_tools:
            listed = client.request("tools/list")
            tools = listed.get("result", {}).get("tools", [])
            if not args.data_only:
                print("TOOLS", len(tools), [tool["name"] for tool in tools])
        if args.call:
            arguments = (
                json.loads(Path(args.arguments_file).read_text(encoding="utf-8-sig"))
                if args.arguments_file
                else json.loads(args.arguments)
            )
            response = client.request(
                "tools/call",
                {"name": args.call, "arguments": arguments},
            )
            if args.data_only:
                result = response.get("result", {})
                payload = result.get("structuredContent")
                if payload is None:
                    print(json.dumps(response, ensure_ascii=False))
                else:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print("RESPONSE", json.dumps(response, ensure_ascii=False, indent=2))
    finally:
        rc, err = client.close()
        if not args.data_only:
            print("SERVER_EXIT", rc)
            if err.strip():
                print("SERVER_STDERR", err[-3000:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
