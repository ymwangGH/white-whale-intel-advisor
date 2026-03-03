import json
import os
import subprocess
from dataclasses import dataclass
from typing import List


@dataclass
class McpSearchItem:
    title: str
    url: str
    snippet: str
    published_at: str


class McpSearchClient:
    """
    通过外部命令调用 MCP 检索桥接器。
    """

    def __init__(self, command: str, timeout_sec: int = 30):
        self.command = command.strip()
        self.timeout_sec = timeout_sec

    @classmethod
    def from_env(cls, timeout_sec: int = 30) -> "McpSearchClient | None":
        cmd = os.getenv("MCP_SEARCH_COMMAND", "").strip()
        if not cmd:
            return None
        return cls(command=cmd, timeout_sec=timeout_sec)

    @property
    def enabled(self) -> bool:
        return bool(self.command)

    def search(self, query: str, limit: int = 5) -> List[McpSearchItem]:
        if not self.enabled:
            return []
        cmd = self.command.replace("{query}", query)
        if "{query}" not in self.command:
            cmd = f"{cmd} {query}"
        if "{limit}" in cmd:
            cmd = cmd.replace("{limit}", str(limit))

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
                shell=True,
            )
        except Exception:
            return []
        if proc.returncode != 0:
            return []
        out = (proc.stdout or "").strip()
        if not out:
            return []

        try:
            payload = json.loads(out)
        except Exception:
            return []

        items = payload if isinstance(payload, list) else payload.get("items", [])
        results: List[McpSearchItem] = []
        for x in items:
            url = str(x.get("url", "")).strip()
            if not url:
                continue
            results.append(
                McpSearchItem(
                    title=str(x.get("title", "")).strip(),
                    url=url,
                    snippet=str(x.get("snippet", "")).strip(),
                    published_at=str(x.get("published_at", "未知")).strip(),
                )
            )
            if len(results) >= limit:
                break
        return results
