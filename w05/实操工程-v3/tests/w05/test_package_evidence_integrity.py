"""Copy operations must preserve the preflight evidence version, not bless drift."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]

def module():
    spec=importlib.util.spec_from_file_location('package_integrity',ROOT/'tools/w05_package.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

class CopyIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'source';self.target=self.root/'target'
        self.source.mkdir();(self.source/'proof.json').write_text('original proof')
        self.mod=module()

    def report(self):
        p=self.target/'artifacts/w05/mvp_v1_report.json';p.parent.mkdir(parents=True)
        p.write_text(json.dumps({'baseline_evidence':['proof.json'],'current_evidence':[]}))

    def test_evidence_source_change_between_check_and_copy_is_rejected(self):
        self.report();copy=self.mod.shutil.copy2
        def drift(src,dst):
            Path(src).write_text('replacement proof');return copy(src,dst)
        with patch.object(self.mod.shutil,'copy2',side_effect=drift):
            with self.assertRaisesRegex(ValueError,'PACKAGE_COPY_CHANGED'):
                self.mod.copy_report_evidence(self.source,self.target)

    def test_evidence_target_corruption_is_rejected(self):
        self.report();copy=self.mod.shutil.copy2
        def corrupt(src,dst):
            result=copy(src,dst);Path(dst).write_text('corrupted');return result
        with patch.object(self.mod.shutil,'copy2',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'PACKAGE_COPY_CHANGED'):
                self.mod.copy_report_evidence(self.source,self.target)

    def test_runtime_cannot_rebaseline_to_changed_source(self):
        copy=self.mod.shutil.copy2
        def drift(src,dst):
            Path(src).write_text('changed runtime');return copy(src,dst)
        with patch.object(self.mod,'REQUIRED',('proof.json',)),patch.object(self.mod.shutil,'copy2',side_effect=drift):
            with self.assertRaisesRegex(ValueError,'PACKAGE_COPY_CHANGED'):
                self.mod.copy_runtime(self.source,self.target)

    def test_runtime_target_corruption_is_rejected(self):
        copy=self.mod.shutil.copy2
        def corrupt(src,dst):
            result=copy(src,dst);Path(dst).write_text('corrupt');return result
        with patch.object(self.mod,'REQUIRED',('proof.json',)),patch.object(self.mod.shutil,'copy2',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'PACKAGE_COPY_CHANGED'):
                self.mod.copy_runtime(self.source,self.target)

    def test_normal_copy_and_idempotent_retry_match_independent_hash(self):
        self.report();expected={'proof.json':hashlib.sha256(b'original proof').hexdigest()}
        self.assertEqual(self.mod.copy_report_evidence(self.source,self.target),expected)
        self.assertEqual(self.mod.copy_report_evidence(self.source,self.target),expected)
        self.assertEqual((self.target/'proof.json').read_bytes(),b'original proof')

if __name__=='__main__':unittest.main()
