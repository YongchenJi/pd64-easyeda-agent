#!/usr/bin/env python3
"""
lceda_cli.py — Deterministic Python driver for JLCEDA Pro / EasyEDA Pro CLI (v4.1.70+).

Supports:
  1. Direct `lceda-pro` / `easyeda-pro` binary when runnable on PATH.
  2. macOS sandbox-safe fallback via Node.js + `cli-node.js` with `LCEDA_CLI_CTX`
     talking directly to the running JLCEDA Pro desktop client bridge.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

DEFAULT_APP = Path("/Applications/嘉立创EDA(专业版).app")
DEFAULT_CLI_JS = DEFAULT_APP / "Contents/Resources/app/cli-node.js"
DEFAULT_VERSION_TXT = DEFAULT_APP / "Contents/Resources/app/version.txt"
DEFAULT_NODE_CANDIDATES = [
    shutil.which("node"),
    "/Users/yongchenji/miniconda3/bin/node",
    "/opt/homebrew/bin/node",
    "/usr/local/bin/node",
]
DEFAULT_ENDPOINT = "JLCEDAPro1c6b8104"
DEFAULT_USER_DATA = str(Path.home() / "Library/Application Support/JLCEDA-Pro")
DEFAULT_ONLINE_SERVICE = "https://pro.lceda.cn"


class LcedaCliError(RuntimeError):
    """Raised when an lceda-pro CLI call fails."""


def _find_node() -> str:
    for cand in DEFAULT_NODE_CANDIDATES:
        if cand and Path(cand).is_file():
            return str(cand)
    raise LcedaCliError("Node.js runtime not found for cli-node.js fallback.")


def _read_version() -> str:
    if DEFAULT_VERSION_TXT.is_file():
        raw = DEFAULT_VERSION_TXT.read_text(encoding="utf-8", errors="ignore").strip()
        # Format: "4.1.126.e878aa07.837f8b, 12/04/2026"
        first = raw.split(",")[0].strip()
        parts = first.split(".")
        if len(parts) >= 4:
            return ".".join(parts[:4])
        if first:
            return first
    return "4.1.126.e878aa07"


class LcedaCli:
    """Thin, strict JSON-envelope client for JLCEDA Pro CLI."""

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        session_id: Optional[str] = None,
        timeout: int = 120,
    ) -> None:
        self.node = _find_node()
        self.cli_js = str(DEFAULT_CLI_JS)
        self.version = _read_version()
        self.endpoint = endpoint
        self.timeout = timeout
        self.session_id = session_id

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        ctx = {
            "endpointName": self.endpoint,
            "version": self.version,
            "identity": "JLCEDA Pro",
            "userDataDir": DEFAULT_USER_DATA,
            "onlineService": DEFAULT_ONLINE_SERVICE,
        }
        env["LCEDA_CLI_CTX"] = json.dumps(ctx, ensure_ascii=False)
        return env

    def run_raw(self, args: list[str], timeout: Optional[int] = None) -> tuple[int, str, str]:
        cmd = [self.node, self.cli_js, *args]
        proc = subprocess.run(
            cmd,
            env=self._env(),
            capture_output=True,
            text=True,
            timeout=timeout or self.timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def run_json(self, args: list[str], timeout: Optional[int] = None, check: bool = True) -> dict[str, Any]:
        rc, out, err = self.run_raw(args, timeout=timeout)
        if not out:
            if check:
                raise LcedaCliError(f"Empty stdout (rc={rc}) for {args}: {err}")
            return {"ok": False, "error": {"code": "EMPTY_OUTPUT", "message": err}}
        try:
            data = json.loads(out)
        except json.JSONDecodeError as exc:
            if check:
                raise LcedaCliError(f"Non-JSON stdout (rc={rc}): {out[:400]} | stderr: {err[:400]}") from exc
            return {"ok": False, "error": {"code": "NON_JSON", "message": out}}
        if check and not data.get("ok", False):
            raise LcedaCliError(f"CLI error for {args[:3]}: {json.dumps(data.get('error'), ensure_ascii=False)}")
        return data

    def doctor(self) -> dict[str, Any]:
        return self.run_json(["doctor"])["value"]

    def mode_query(self) -> str:
        return self.run_json(["mode", "query"])["value"]["mode"]

    def session_list(self) -> list[dict[str, Any]]:
        return self.run_json(["session", "list"])["value"]

    def ensure_session(self) -> str:
        if self.session_id:
            return self.session_id
        sessions = self.session_list()
        alive = [s for s in sessions if s.get("status") == "alive"]
        if not alive:
            raise LcedaCliError("No alive JLCEDA Pro session found. Please open JLCEDA Pro desktop client.")
        self.session_id = alive[0]["sessionId"]
        return self.session_id

    def invoke(self, js_code: str, session_id: Optional[str] = None, timeout: Optional[int] = None) -> Any:
        sid = session_id or self.ensure_session()
        res = self.run_json(["invoke", "--session", sid, "--code", js_code], timeout=timeout)
        return res.get("value")

    def invoke_file(self, js_code: str, session_id: Optional[str] = None, timeout: Optional[int] = None) -> Any:
        import tempfile
        sid = session_id or self.ensure_session()
        fd, tmp_path = tempfile.mkstemp(prefix="lceda_cli_", suffix=".js")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(js_code)
            res = self.run_json(
                ["invoke", "--session", sid, "--code-file", tmp_path, "--timeout", str(int((timeout or self.timeout) * 1000))],
                timeout=(timeout or self.timeout) + 15,
            )
            return res.get("value")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    def doc_api(
        self,
        class_name: Optional[str] = None,
        method_name: Optional[str] = None,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        args = ["doc", "api"]
        if search:
            args += ["--search", search]
        if class_name:
            args += ["--class-name", class_name]
        if method_name:
            args += ["--method-name", method_name]
        return self.run_json(args)["value"]

    def format_validate(self, file_path: str) -> dict[str, Any]:
        return self.run_json(["format", "validate", "--file", file_path])["value"]


def main() -> int:
    parser = argparse.ArgumentParser(description="JLCEDA Pro CLI Python wrapper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    sub.add_parser("mode")
    sub.add_parser("sessions")
    p_inv = sub.add_parser("invoke")
    p_inv.add_argument("--code", required=True)
    p_inv.add_argument("--session", default=None)
    p_doc = sub.add_parser("doc")
    p_doc.add_argument("--search", default=None)
    p_doc.add_argument("--class-name", dest="class_name", default=None)
    p_doc.add_argument("--method-name", dest="method_name", default=None)

    args = parser.parse_args()
    cli = LcedaCli()
    if args.cmd == "doctor":
        print(json.dumps(cli.doctor(), ensure_ascii=False, indent=2))
    elif args.cmd == "mode":
        print(cli.mode_query())
    elif args.cmd == "sessions":
        print(json.dumps(cli.session_list(), ensure_ascii=False, indent=2))
    elif args.cmd == "invoke":
        print(json.dumps(cli.invoke(args.code, session_id=args.session), ensure_ascii=False, indent=2))
    elif args.cmd == "doc":
        print(json.dumps(cli.doc_api(args.class_name, args.method_name, args.search), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
