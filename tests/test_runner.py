from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from src.runner import run_sdk_agent


class RunnerIntegrationTests(unittest.TestCase):
    def test_trivial_agent_call_and_qbt_help(self) -> None:
        """Run the requested smoke call when Codex and built Rust tools are available."""
        root = Path(__file__).resolve().parents[1]
        qbt_name = "qbt.exe" if os.name == "nt" else "qbt"
        qbt = root / "rust" / "target" / "release" / qbt_name
        if not qbt.exists() or shutil.which("codex") is None:
            self.skipTest("requires a successful Rust release build and Codex CLI")
        data_dir = root / "data" / "dataroom"
        output_dir = root / "artifacts" / "test_runner"
        answer = asyncio.run(run_sdk_agent(data_dir, output_dir, "What files are available?", project_root=root))
        self.assertTrue(answer)
        help_result = subprocess.run([str(qbt), "--help"], capture_output=True, text=True, check=True)
        self.assertIn("Usage", help_result.stdout + help_result.stderr)


if __name__ == "__main__":
    unittest.main()
