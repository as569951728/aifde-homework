#!/usr/bin/env python3
"""Discover all W05 tests; retain failures and never overwrite prior results."""
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
import argparse
import hashlib
import importlib.util
import json
import sys
import traceback
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'platform'))


def discover(*, errors=None):
    """Keep the public three-value result and existing file/case identifiers.

    A caller supplying errors can retain discovery failures and run the other
    files. Without that sink, a broken import still raises as before.
    """
    files = sorted((ROOT / 'tests/w05').glob('test_*.py')) + sorted((ROOT / 'tests').glob('test_w05*.py'))
    suite, items, hashes = unittest.TestSuite(), [], {}

    def flatten(group):
        for item in group:
            if isinstance(item, unittest.TestSuite):
                yield from flatten(item)
            else:
                yield item

    for i, path in enumerate(files):
        name = str(path.relative_to(ROOT))
        modname = 'w05_suite_' + str(i)
        try:
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            spec = importlib.util.spec_from_file_location(modname, path)
            module = importlib.util.module_from_spec(spec)
            # unittest resolves setUpModule/tearDownModule through sys.modules.
            sys.modules[modname] = module
            spec.loader.exec_module(module)
            group = unittest.defaultTestLoader.loadTestsFromModule(module)
            discovered = []
            for test in flatten(group):
                method = test.id().removeprefix(modname + '.')
                logical = name + '::' + method
                setattr(test, 'stable_test_id', logical)
                discovered.append({'id': logical, 'file': name, 'method': method})
            items.extend(discovered)
            suite.addTests(group)
        except Exception as exc:
            sys.modules.pop(modname, None)
            if errors is None:
                raise
            errors.append({'file': name, 'type': type(exc).__name__, 'message': str(exc), 'traceback': traceback.format_exc()})
    duplicate_ids = sorted(name for name, count in Counter(x['id'] for x in items).items() if count > 1)
    if duplicate_ids:
        if errors is None:
            raise ValueError('DUPLICATE_TEST_ID')
        errors.append({'file': '<test-discovery>', 'type': 'ValueError', 'code': 'DUPLICATE_TEST_ID',
                       'message': 'DUPLICATE_TEST_ID: ' + ', '.join(duplicate_ids),
                       'duplicate_test_ids': duplicate_ids, 'traceback': ''})
        # Ambiguous identifiers cannot produce a reliable case-level record.
        # Keep the discovered entries for diagnosis, but execute no test.
        suite = unittest.TestSuite()
    return suite, items, hashes


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}
        self.fixture_outcomes = []
        self.infrastructure_errors = []

    def record(self, test, result):
        stable = getattr(test, 'stable_test_id', None)
        if stable is not None:
            self.outcomes[stable] = result
            return
        # Class/module setup and teardown failures use unittest._ErrorHolder,
        # not a test method. Do not invent a completed case or lose the report.
        event = {'id': test.id(), 'result': result}
        self.fixture_outcomes.append(event)
        if result == 'error':
            self.infrastructure_errors.append(event)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, 'failed')

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, 'error')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'skipped: ' + reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, 'expected_failure')

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, 'unexpected_success')

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(test, 'failed_subtest')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--output', required=True, help='A new directory for this listing or run')
    args = parser.parse_args()
    out = Path(args.output)
    if out.exists():
        raise ValueError('NEW_OUTPUT_REQUIRED')
    out.mkdir(parents=True, exist_ok=False)
    discovery_errors = []
    suite, items, files = discover(errors=discovery_errors)
    run_errors = [] if items else ['NO_TESTS_DISCOVERED']
    duplicate_ids = sorted({name for err in discovery_errors for name in err.get('duplicate_test_ids', [])})
    if duplicate_ids:
        run_errors.append('DUPLICATE_TEST_ID')
    report = {'at': datetime.now(timezone.utc).isoformat(), 'mode': 'discovery_only' if args.list else 'test_run',
              'tests_discovered': len(items), 'test_files': files, 'cases': items,
              'discovery_errors': discovery_errors, 'run_errors': run_errors, 'duplicate_test_ids': duplicate_ids}
    valid_discovery = not discovery_errors and not run_errors
    if not args.list:
        with (out / 'tests.log').open('w') as stream:
            for err in discovery_errors:
                stream.write('DISCOVERY ERROR: ' + err['file'] + '\n' + err['message'] + '\n' + err['traceback'] + '\n')
            result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=Result).run(suite)
        report.update(success=valid_discovery and result.wasSuccessful(), tests_run=result.testsRun,
                      failures=len(result.failures), errors=len(result.errors) + len(discovery_errors),
                      skipped=len(result.skipped), outcomes=result.outcomes,
                      infrastructure_errors=result.infrastructure_errors, fixture_outcomes=result.fixture_outcomes,
                      expected_failures=len(result.expectedFailures), unexpected_successes=len(result.unexpectedSuccesses))
        for case in items:
            case['result'] = result.outcomes.get(case['id'], 'not_completed')
    (out / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'output': str(out), 'mode': report['mode'], 'tests': len(items), 'success': report.get('success')}, ensure_ascii=False))
    return int(not (valid_discovery if args.list else report['success']))


if __name__ == '__main__':
    sys.exit(main())
