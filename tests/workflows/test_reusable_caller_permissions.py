import re
import unittest
from pathlib import Path


WORKFLOW_DIR = Path(".github/workflows")
REUSABLE_CALL = "uses: ./.github/workflows/spotify-sync-reusable.yml"
REQUIRED_PERMISSIONS = "    permissions:\n      contents: write"


def reusable_caller_blocks():
    callers = []
    for workflow_path in sorted(WORKFLOW_DIR.glob("*.yml")):
        lines = workflow_path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if line.strip() != REUSABLE_CALL:
                continue
            start = index
            while start >= 0 and not re.fullmatch(r"  [A-Za-z0-9_-]+:", lines[start]):
                start -= 1
            end = index + 1
            while end < len(lines) and not re.match(r"^  \S", lines[end]):
                end += 1
            callers.append((workflow_path, "\n".join(lines[start:end])))
    return callers


class ReusableCallerPermissionTests(unittest.TestCase):
    def test_every_reusable_workflow_caller_grants_contents_write(self):
        callers = reusable_caller_blocks()
        self.assertTrue(callers, "No reusable workflow caller found")

        missing_permissions = [
            str(path)
            for path, job_block in callers
            if REQUIRED_PERMISSIONS not in job_block
        ]
        self.assertEqual(missing_permissions, [])


if __name__ == "__main__":
    unittest.main()
