"""Exercise the distribution without access to the source checkout."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


class PackagingTests(unittest.TestCase):
    def test_wheel_contains_schemas_and_customer_decisions(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            source = workspace / "source"
            source.mkdir()
            for name in ("pyproject.toml", "README.md"):
                shutil.copy2(root / name, source / name)
            for name in ("src", "schemas", "artifacts/rules"):
                shutil.copytree(root / name, source / name,
                                ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
            build = subprocess.run(
                [sys.executable, "-c", "from setuptools.build_meta import build_wheel; build_wheel('dist')"],
                cwd=source, text=True, capture_output=True,
            )
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            wheel = next((source / "dist").glob("*.whl"))
            library = workspace / "library"
            with zipfile.ZipFile(wheel) as archive:
                self.assertIn("ai36_pdf/policy_data/customer_decisions.v1.json", archive.namelist())
                archive.extractall(library)
            # Remove the build snapshot so a repository-relative fallback cannot pass.
            shutil.rmtree(source)
            script = (
                "import json, ai36_pdf; "
                "from ai36_pdf.decision_rules import load_customer_decisions; "
                "from ai36_pdf.validation import require_valid; "
                "p=load_customer_decisions(); require_valid('customer_decisions', p); "
                "print(json.dumps({'module': ai36_pdf.__file__, 'answers': len(p['decisions'])}))"
            )
            runtime = subprocess.run(
                [sys.executable, "-c", script], cwd=workspace,
                env={**os.environ, "PYTHONPATH": str(library)}, text=True, capture_output=True,
            )
            self.assertEqual(runtime.returncode, 0, runtime.stdout + runtime.stderr)
            evidence = json.loads(runtime.stdout)
            self.assertEqual(evidence["answers"], 9)
            self.assertTrue(Path(evidence["module"]).is_relative_to(library))
