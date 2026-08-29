import ast
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class EntrypointTests(unittest.TestCase):
    def test_main_guard_is_after_all_function_definitions(self):
        source = (PROJECT_ROOT / "src" / "codex_reset_notifier.py").read_text(
            encoding="utf-8"
        )
        module = ast.parse(source)
        last_function = max(
            node.lineno for node in module.body if isinstance(node, ast.FunctionDef)
        )
        main_guards = [
            node
            for node in module.body
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        ]

        self.assertEqual(1, len(main_guards))
        self.assertGreater(main_guards[0].lineno, last_function)


if __name__ == "__main__":
    unittest.main()
