"""Orca CLI bridge enabling custom agent selection, launch, handoff, and session reading."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class OrcaInstalledAgent:
    id: str
    name: str
    is_default: bool = False


@dataclass(slots=True)
class OrcaWorktreeInfo:
    id: str
    display_name: str
    path: str
    repo: str = ""


@dataclass(slots=True)
class OrcaSessionInfo:
    orca_session_id: str
    agent: str
    kind: str
    state: str
    workspace: str
    title: str
    last_message: str = ""


@dataclass(slots=True)
class OrcaDispatchResult:
    ok: bool
    mode: str  # "launch" | "handoff"
    command: list[str] = field(default_factory=list)
    session_handle: str = ""
    outcome_kind: str = ""
    detail: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class OrcaBridge:
    """Thin subprocess wrapper over the local `orca` CLI with `--json` parsing."""

    def __init__(self, executable: str | None = None, timeout_sec: float = 20.0) -> None:
        env_cmd = os.environ.get("ORCA_CLI_COMMAND", "").strip()
        self.executable = (executable or "").strip() or env_cmd or "orca"
        self.timeout_sec = timeout_sec

    def _run_json(self, args: list[str]) -> tuple[bool, dict[str, Any], str]:
        cmd = [self.executable, *args]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_sec,
                creationflags=creationflags,
            )
        except FileNotFoundError:
            return False, {}, f"未找到 Orca 可执行文件: {self.executable}"
        except subprocess.TimeoutExpired:
            return False, {}, f"调用 Orca 超时 ({self.timeout_sec}s): {' '.join(cmd)}"
        except Exception as exc:
            return False, {}, f"执行 Orca 命令失败: {exc}"

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        parsed: dict[str, Any] = {}
        if stdout:
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                # Some versions emit log lines before final JSON object
                start = stdout.find("{")
                if start != -1:
                    try:
                        parsed = json.loads(stdout[start:])
                    except json.JSONDecodeError:
                        parsed = {"raw_stdout": stdout}

        ok = proc.returncode == 0 and parsed.get("ok", True)
        err_msg = ""
        if not ok:
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj)
            elif isinstance(err_obj, str):
                err_msg = err_obj
            else:
                err_msg = stderr or stdout or f"退出码 {proc.returncode}"
        return bool(ok), parsed, err_msg

    def check_status(self) -> tuple[bool, str]:
        ok, data, err = self._run_json(["status", "--json"])
        if not ok:
            return False, err or "Orca 未运行"
        app_info = (data.get("result") or {}).get("app") or {}
        running = bool(app_info.get("running", True))
        return running, ("Orca 运行中" if running else "Orca 未启动")

    def list_installed_agents(self) -> list[OrcaInstalledAgent]:
        ok, data, _ = self._run_json(["agent", "installed", "--json"])
        if not ok:
            return []
        raw_agents = (data.get("result") or {}).get("agents") or []
        return [
            OrcaInstalledAgent(
                id=str(a.get("id") or ""),
                name=str(a.get("name") or a.get("id") or ""),
                is_default=bool(a.get("default")),
            )
            for a in raw_agents
            if a.get("id")
        ]

    def list_worktrees(self) -> list[OrcaWorktreeInfo]:
        ok, data, _ = self._run_json(["worktree", "list", "--json"])
        if not ok:
            return []
        raw = (data.get("result") or {}).get("worktrees") or []
        out: list[OrcaWorktreeInfo] = []
        for wt in raw:
            if wt.get("isArchived"):
                continue
            wid = str(wt.get("id") or "")
            path = str(wt.get("path") or "")
            if not wid:
                continue
            out.append(
                OrcaWorktreeInfo(
                    id=wid,
                    display_name=str(wt.get("displayName") or Path(path).name or wid),
                    path=path,
                    repo=str(wt.get("repo") or wt.get("projectId") or ""),
                )
            )
        return out

    def list_running_agents(self) -> list[OrcaSessionInfo]:
        ok, data, _ = self._run_json(["agent", "list", "--json"])
        if not ok:
            return []
        raw = (data.get("result") or {}).get("agents") or []
        out: list[OrcaSessionInfo] = []
        for a in raw:
            sid = str(a.get("orcaSessionId") or "")
            if not sid:
                continue
            out.append(
                OrcaSessionInfo(
                    orca_session_id=sid,
                    agent=str(a.get("agent") or ""),
                    kind=str(a.get("kind") or ""),
                    state=str(a.get("state") or ""),
                    workspace=str(a.get("workspace") or ""),
                    title=str(a.get("title") or ""),
                    last_message=str(a.get("lastAssistantMessage") or ""),
                )
            )
        return out

    def build_launch_args(
        self,
        agent_id: str,
        prompt: str,
        worktree_selector: str = "",
        model: str = "",
        effort: str = "",
        surface: str = "auto",
        focus: bool = True,
    ) -> list[str]:
        args = ["agent", "launch", "--agent", agent_id]
        if worktree_selector.strip():
            args.extend(["--worktree", worktree_selector.strip()])
        if model.strip():
            args.extend(["--model", model.strip()])
            if effort.strip():
                args.extend(["--effort", effort.strip()])
        if surface in ("chat", "terminal"):
            args.extend(["--surface", surface])
        if focus:
            args.append("--focus")
        if prompt.strip():
            args.extend(["--prompt", prompt.strip()])
        args.append("--json")
        return args

    def launch_agent(
        self,
        agent_id: str,
        prompt: str,
        worktree_selector: str = "",
        model: str = "",
        effort: str = "",
        surface: str = "auto",
        focus: bool = True,
        prompt_file: Path | None = None,
    ) -> OrcaDispatchResult:
        effective_prompt = prompt.strip()
        if prompt_file is not None:
            prompt_file.parent.mkdir(parents=True, exist_ok=True)
            prompt_file.write_text(effective_prompt, encoding="utf-8")
            # Keep command-line prompt concise & shell-safe if huge, pointing to prompt_file too
            if len(effective_prompt) > 3500:
                effective_prompt = (
                    f"请先完整读取指令文件 {prompt_file} 并严格按其中的要求执行图片溯源与整理任务。"
                )

        args = self.build_launch_args(
            agent_id=agent_id,
            prompt=effective_prompt,
            worktree_selector=worktree_selector,
            model=model,
            effort=effort,
            surface=surface,
            focus=focus,
        )
        ok, data, err = self._run_json(args)
        result = data.get("result") or {}
        launch = result.get("launch") or {}
        outcome = launch.get("outcome") or {}
        receipt = launch.get("receipt") or {}

        handle = str(
            outcome.get("handle")
            or result.get("agentTerminalHandle")
            or result.get("orcaSessionId")
            or ""
        )
        kind = str(outcome.get("kind") or "")
        detail = str(receipt.get("detail") or err or ("已派发到 Orca" if ok else "启动失败"))

        return OrcaDispatchResult(
            ok=ok,
            mode="launch",
            command=[self.executable, *args],
            session_handle=handle,
            outcome_kind=kind,
            detail=detail,
            raw=data,
        )

    def handoff_to_session(
        self,
        session_id: str,
        subject: str,
        prompt: str,
        body_file: Path,
    ) -> OrcaDispatchResult:
        body_file.parent.mkdir(parents=True, exist_ok=True)
        body_file.write_text(prompt, encoding="utf-8")
        target = session_id if session_id.startswith("orca_session_id:") else f"orca_session_id:{session_id}"
        args = [
            "orchestration",
            "send",
            "--to",
            target,
            "--subject",
            subject,
            "--type",
            "handoff",
            "--body-file",
            str(body_file),
            "--json",
        ]
        ok, data, err = self._run_json(args)
        return OrcaDispatchResult(
            ok=ok,
            mode="handoff",
            command=[self.executable, *args],
            session_handle=target,
            detail="已成功投递交接任务到指定 Orca 会话" if ok else (err or "投递失败"),
            raw=data,
        )

    def read_session(self, session_id: str) -> tuple[bool, dict[str, Any], str]:
        target = (
            session_id
            if (session_id.startswith("orca_session_id:") or session_id.startswith("term_"))
            else f"orca_session_id:{session_id}"
        )
        return self._run_json(["agent", "read", target, "--json"])
