"""Portable package requirements: independent file list and fail-closed copies."""
from pathlib import Path
import importlib.util
import hashlib
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('package_runtime', ROOT / 'tools/w05_package.py')

# Independent approved runtime contract, traced from native prepare/bind/query
# and product initialization. Never derive fixtures or expected files from the
# implementation's REQUIRED: deleting a dependency there must fail these tests.
EXPECTED_RUNTIME_FILES = (
    'requirements-w05.lock.txt',
    'tools/w05.py', 'tools/w05_check.py', 'tools/w05_deepseek.py',
    'tools/product.py', 'tools/w03.py',
    'customer/w05/solution.py', 'customer/w05/service.py',
    'customer/w05/member.linkml.yaml', 'customer/w05/agent_adapter.py',
    'customer/w05/agent_adapter_current.py',
    'platform/fde_product/metrics/engine.py',
    'platform/fde_product/w05/projection.py',
    'platform/fde_product/w05/prepare.py',
    'platform/fde_product/w05/binding.py',
    'product/system_prompt.txt', 'product/w03_intent_prompt.txt',
    'product/w03_answer_prompt.txt',
    'templates/w03/dimension_targets.json',
    'templates/w03/models/members.sql', 'templates/w03/models/stores.sql',
    'templates/w03/models/orders.sql', 'templates/w03/models/cards.sql',
    'templates/w03/models/time_spine.sql', 'templates/w03/models/time_spine.yml',
    'sample_data/manifest.json', 'sample_data/coverage.csv',
    'sample_data/members.csv', 'sample_data/stores.csv', 'sample_data/orders.csv',
)


class PackageRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.util.module_from_spec(SPEC)
        SPEC.loader.exec_module(self.module)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / 'source'
        self.target = Path(self.tmp.name) / 'target'
        for name in EXPECTED_RUNTIME_FILES:
            p = self.source / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('fixture:' + name)

    def missing(self, name):
        (self.source / name).unlink()
        with self.assertRaisesRegex(ValueError, 'PACKAGE_RUNTIME_MISSING'):
            self.module.copy_runtime(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_missing_orders_model_stops_before_copy(self):
        self.missing('templates/w03/models/orders.sql')

    def test_missing_dimension_default_even_with_library_override(self):
        self.missing('templates/w03/dimension_targets.json')

    def test_missing_metric_worker_stops_before_copy(self):
        self.missing('tools/w03.py')

    def test_missing_sample_data_for_default_product_entry(self):
        self.missing('sample_data/orders.csv')

    def test_missing_current_agent_adapter(self):
        self.missing('customer/w05/agent_adapter_current.py')

    def test_copies_exact_bytes_and_all_required_dependencies(self):
        result = self.module.copy_runtime(self.source, self.target)
        self.assertEqual(result, self.module.inventory(self.target))
        for name in EXPECTED_RUNTIME_FILES:
            self.assertEqual((self.source / name).read_bytes(), (self.target / name).read_bytes())
        self.assertEqual(result, self.module.copy_runtime(self.source, self.target))

    def test_refuses_conflicting_existing_file_without_partial_copy(self):
        p = self.target / 'tools/w03.py'
        p.parent.mkdir(parents=True)
        p.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_RUNTIME_CONFLICT'):
            self.module.copy_runtime(self.source, self.target)
        self.assertEqual(list(x for x in self.target.rglob('*') if x.is_file()), [p])
        self.assertEqual(p.read_text(), 'changed')

    def test_rejects_symlink_to_external_dependency(self):
        p = self.source / 'tools/w03.py'
        p.unlink()
        external = Path(self.tmp.name) / 'external.py'
        external.write_text('outside')
        p.symlink_to(external)
        with self.assertRaisesRegex(ValueError, 'PACKAGE_RUNTIME_EXTERNAL'):
            self.module.inventory(self.source)

    def test_required_contract_covers_native_models_and_launchers(self):
        required = set(self.module.REQUIRED)
        self.assertTrue({'members.sql', 'stores.sql', 'orders.sql', 'cards.sql', 'time_spine.sql', 'time_spine.yml'} <= {Path(p).name for p in required})
        self.assertTrue({'tools/w05.py', 'tools/w05_deepseek.py', 'tools/w05_check.py', 'tools/product.py', 'tools/w03.py'} <= required)
        self.assertIn('requirements-w05.lock.txt', required)
        self.assertEqual(required, set(EXPECTED_RUNTIME_FILES))
        self.assertEqual(len(self.module.REQUIRED), len(EXPECTED_RUNTIME_FILES))

    def test_inventory_hashes_are_computed_from_independent_file_bytes(self):
        expected = {name: hashlib.sha256(('fixture:' + name).encode()).hexdigest()
                    for name in EXPECTED_RUNTIME_FILES}
        self.assertEqual(self.module.inventory(self.source), expected)
        self.assertEqual(self.module.copy_runtime(self.source, self.target), expected)

    def test_each_declared_dependency_is_required(self):
        for name in EXPECTED_RUNTIME_FILES:
            with self.subTest(path=name):
                path = self.source / name
                original = path.read_bytes()
                path.unlink()
                try:
                    with self.assertRaisesRegex(ValueError, 'PACKAGE_RUNTIME_MISSING'):
                        self.module.inventory(self.source)
                finally:
                    path.write_bytes(original)

    def evidence_fixture(self, paths):
        import json
        p = self.target / 'artifacts/w05/mvp_v1_report.json'
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({'baseline_evidence': paths[:1], 'current_evidence': paths[1:]}))

    def test_copies_all_report_evidence_exactly(self):
        self.evidence_fixture(['baseline.json', 'current.json'])
        for n in ['baseline.json', 'current.json']:
            (self.source / n).write_text(n)
        result = self.module.copy_report_evidence(self.source, self.target)
        self.assertEqual(set(result), {'baseline.json', 'current.json'})
        for n in result:
            self.assertEqual((self.target / n).read_text(), n)

    def test_missing_report_evidence_stops_before_partial_copy(self):
        self.evidence_fixture(['baseline.json', 'missing.json'])
        (self.source / 'baseline.json').write_text('old')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_EVIDENCE_MISSING'):
            self.module.copy_report_evidence(self.source, self.target)
        self.assertFalse((self.target / 'baseline.json').exists())

    def test_evidence_paths_cannot_escape_package(self):
        self.evidence_fixture(['../external.json'])
        with self.assertRaisesRegex(ValueError, 'PACKAGE_EVIDENCE_PATH'):
            self.module.copy_report_evidence(self.source, self.target)

    def test_evidence_conflict_keeps_existing_version(self):
        self.evidence_fixture(['baseline.json'])
        (self.source / 'baseline.json').write_text('source')
        (self.target / 'baseline.json').write_text('existing')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_EVIDENCE_CONFLICT'):
            self.module.copy_report_evidence(self.source, self.target)
        self.assertEqual((self.target / 'baseline.json').read_text(), 'existing')


if __name__ == '__main__':
    unittest.main()
