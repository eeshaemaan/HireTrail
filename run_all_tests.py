"""Run all ten offline test files in separate processes."""

import subprocess
import sys
from pathlib import Path

TESTS = [
    "test_matching", "test_evidence", "test_external_jobs",
    "test_llm_decision", "test_agent_memory", "test_agent_workflow",
    "test_action_executor",
    "test_multi_agent_reflection",
    "test_semantic_mcp_eval",
    "test_web_api",
]

root = Path(__file__).resolve().parent
passed = 0

for name in TESTS:
    done = subprocess.run([sys.executable, str(root / f"{name}.py")],
                          capture_output=True, text=True, cwd=str(root))
    ok = done.returncode == 0
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}")

    if not ok:
        print((done.stdout + done.stderr)[-1500:])

print(f"\n{passed}/{len(TESTS)} test files passed")
sys.exit(0 if passed == len(TESTS) else 1)
