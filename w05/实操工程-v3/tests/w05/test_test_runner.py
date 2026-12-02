"""Runner contract in tiny isolated projects; never recursively run this suite."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
PASS = 'import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): self.assertEqual(2 + 2, 4)\n'

class TestRunnerContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='w05-runner-contract-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'tools').mkdir()
        shutil.copy2(ROOT / 'tools/w05_tests.py', self.root / 'tools/w05_tests.py')

    def run_project(self, files, listing=False):
        for name, body in files.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(body))
        args = [sys.executable, 'tools/w05_tests.py', '--output', 'results']
        if listing:
            args.append('--list')
        proc = subprocess.run(args, cwd=self.root, capture_output=True, text=True, timeout=20)
        report = self.root / 'results/results.json'
        self.assertTrue(report.is_file(), proc.stderr)
        return proc, json.loads(report.read_text())

    def test_normal_paths_keep_stable_ids(self):
        p, r = self.run_project({'tests/w05/test_a.py': PASS, 'tests/test_w05_b.py': PASS})
        self.assertEqual(p.returncode, 0)
        self.assertTrue(r['success'])
        self.assertEqual((r['tests_discovered'], r['tests_run']), (2, 2))
        self.assertEqual(set(r['outcomes']), {'tests/w05/test_a.py::Case.test_ok', 'tests/test_w05_b.py::Case.test_ok'})
        self.assertEqual(set(r['outcomes'].values()), {'passed'})

    def test_assertion_failure_preserves_actual_case(self):
        p, r = self.run_project({'tests/w05/test_a.py': PASS.replace('2 + 2, 4', '2 + 2, 5')})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual(r['failures'], 1)
        self.assertEqual(r['cases'][0]['result'], 'failed')

    def test_setup_class_error_retains_report_and_not_completed_case(self):
        body = PASS + ' @classmethod\n def setUpClass(cls): raise RuntimeError("class setup failure")\n'
        p, r = self.run_project({'tests/w05/test_a.py': body})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual((r['errors'], r['tests_run']), (1, 0))
        self.assertEqual(r['cases'][0]['result'], 'not_completed')
        self.assertTrue(any('setUpClass' in e['id'] for e in r['infrastructure_errors']))

    def test_teardown_class_error_keeps_passed_case_but_fails_run(self):
        body = PASS + ' @classmethod\n def tearDownClass(cls): raise RuntimeError("class teardown failure")\n'
        p, r = self.run_project({'tests/w05/test_a.py': body})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual((r['errors'], r['tests_run']), (1, 1))
        self.assertEqual(r['cases'][0]['result'], 'passed')
        self.assertTrue(any('tearDownClass' in e['id'] for e in r['infrastructure_errors']))

    def test_module_setup_is_executed_and_reported(self):
        body = PASS + '\ndef setUpModule(): raise RuntimeError("module setup failure")\n'
        p, r = self.run_project({'tests/w05/test_a.py': body})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual((r['errors'], r['tests_run']), (1, 0))
        self.assertEqual(r['cases'][0]['result'], 'not_completed')
        self.assertTrue(any('setUpModule' in e['id'] for e in r['infrastructure_errors']))

    def test_import_failure_retained_without_hiding_other_tests(self):
        p, r = self.run_project({'tests/w05/test_a.py': 'raise RuntimeError("import failure")\n', 'tests/w05/test_b.py': PASS})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual((r['tests_discovered'], r['tests_run']), (1, 1))
        self.assertEqual(r['cases'][0]['result'], 'passed')
        self.assertEqual(r['discovery_errors'][0]['file'], 'tests/w05/test_a.py')
        self.assertEqual(r['discovery_errors'][0]['type'], 'RuntimeError')
        self.assertIn('tests/w05/test_a.py', r['test_files'])

    def test_empty_discovery_cannot_report_success(self):
        p, r = self.run_project({})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual(r['tests_discovered'], 0)
        self.assertIn('NO_TESTS_DISCOVERED', r['run_errors'])

    def test_failing_subtest_is_not_overwritten_as_passed(self):
        body = '''\
            import unittest
            class Case(unittest.TestCase):
                def test_table(self):
                    for value in [1, 2]:
                        with self.subTest(value=value):
                            self.assertEqual(value, 1)
            '''
        p, r = self.run_project({'tests/w05/test_a.py': body})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertEqual(r['cases'][0]['result'], 'failed_subtest')

    def test_skipped_case_is_reported_separately(self):
        body = PASS + ' @unittest.skip("explicit missing dependency")\n def test_skip(self): self.fail("must not execute")\n'
        p, r = self.run_project({'tests/w05/test_a.py': body})
        self.assertEqual(p.returncode, 0)
        self.assertEqual((r['tests_run'], r['skipped']), (2, 1))
        self.assertEqual(sum(x['result'] == 'passed' for x in r['cases']), 1)
        self.assertEqual(sum(x['result'].startswith('skipped:') for x in r['cases']), 1)

    def test_listing_does_not_execute_test_methods(self):
        p, r = self.run_project({'tests/w05/test_a.py': PASS.replace('self.assertEqual(2 + 2, 4)', 'self.fail("must not execute during list")')}, listing=True)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(r['mode'], 'discovery_only')
        self.assertNotIn('tests_run', r)
        self.assertEqual(r['tests_discovered'], 1)

    def test_duplicate_alias_ids_preserve_report_without_running_any_case(self):
        body = PASS.replace('self.assertEqual(2 + 2, 4)', "__import__('pathlib').Path('unexpected-execution').write_text('ran')") + '\nCaseAlias = Case\n'
        p, r = self.run_project({'tests/w05/test_a.py': body, 'tests/w05/test_b.py': PASS})
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(r['success'])
        self.assertIn('DUPLICATE_TEST_ID', r['run_errors'])
        self.assertEqual(r['duplicate_test_ids'], ['tests/w05/test_a.py::Case.test_ok'])
        self.assertEqual(r['tests_run'], 0)
        self.assertEqual(r['outcomes'], {})
        self.assertTrue(all(c['result'] == 'not_completed' for c in r['cases']))
        self.assertFalse((self.root / 'unexpected-execution').exists())

    def test_existing_output_is_not_overwritten(self):
        self.run_project({'tests/w05/test_a.py': PASS})
        p = self.root / 'results/results.json'
        before = p.read_bytes()
        rerun = subprocess.run([sys.executable, 'tools/w05_tests.py', '--output', 'results'], cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(rerun.returncode, 0)
        self.assertEqual(before, p.read_bytes())

if __name__ == '__main__':
    unittest.main()
