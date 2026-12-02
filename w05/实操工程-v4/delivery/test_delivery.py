"""Delivery-only regression; the original 504 tests remain byte-for-byte intact."""
from pathlib import Path
from unittest.mock import patch
import hashlib, importlib.util, json, tempfile, unittest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('delivery_tools',ROOT/'tools/w05_delivery.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'source';self.root.mkdir()
    def test_missing_dependency_is_error(self):
        with self.assertRaisesRegex(ValueError,'DELIVERY_HASH_OR_MISSING'):
            m.check_files(self.root,{'old/catalog.json':'0'*64})
    def test_corrupt_dependency_is_error(self):
        (self.root/'x.json').write_text('changed')
        with self.assertRaisesRegex(ValueError,'DELIVERY_HASH_OR_MISSING'):
            m.check_files(self.root,{'x.json':hashlib.sha256(b'original').hexdigest()})
    def test_exact_dependency_is_accepted(self):
        (self.root/'x.json').write_bytes(b'original')
        self.assertEqual(m.check_files(self.root,{'x.json':hashlib.sha256(b'original').hexdigest()}),1)
    def test_external_path_rejected(self):
        with self.assertRaisesRegex(ValueError,'UNSAFE_DELIVERY_PATH'):
            m.check_files(self.root,{'../outside':'0'*64})
    def test_new_export_never_overwrites_an_existing_directory(self):
        with self.assertRaisesRegex(ValueError,'NEW_EXPORT_REQUIRED'):
            m.fresh_export(self.root)
    def test_wrong_raw_version_does_not_copy(self):
        m.dump(self.root/'requests/raw-input-provenance.json',{'raw_files_sha256':{'data.csv':'0'*64}})
        raw=Path(self.temp.name)/'raw';raw.mkdir();(raw/'data.csv').write_text('wrong version')
        with patch.object(m,'ROOT',self.root):
            with self.assertRaisesRegex(ValueError,'DELIVERY_HASH_OR_MISSING'):m.restore(raw)
        self.assertFalse((self.root/'data').exists())
    def test_new_binding_export_survives_supplement_and_old_precheck(self):
        m.dump(self.root/'requests/export.json',{'prepared':'work/new-prepared','binding':'work/new-home/member-binding.json'})
        m.dump(self.root/'work/new-home/member-binding.json',{'id':'new-binding'})
        m.dump(self.root/'work/new-prepared/prepared-inputs.json',{'new':True})
        old={'artifacts/w05/model-binding.json':{'id':'old-proof'},'artifacts/w05/precheck.json':{'passed':False},'docs/proof.json':{'kept':True}}
        for name,value in old.items():m.dump(self.root/name,value)
        m.dump(self.root/'file-manifest.json',{'files':{n:m.sha(self.root/n) for n in old}})
        out=Path(self.temp.name)/'new-export';calls=[]
        def command(args,**kwargs):
            calls.append(args)
            if args[1]=='tools/w05.py':
                m.dump(out/'artifacts/w05/model-binding.json',{'id':'new-proof'})
            else:
                self.assertEqual(m.read(out/'artifacts/w05/model-binding.json'),{'id':'new-proof'})
                self.assertFalse((out/'artifacts/w05/precheck.json').exists())
                self.assertIn(str(self.root/'work/new-home/member-binding.json'),args)
                m.dump(out/'artifacts/w05/precheck.json',{'passed':True,'checks':{'fresh_binding':True}})
        with patch.object(m,'ROOT',self.root),patch.object(m,'preflight'),patch.object(m.subprocess,'run',side_effect=command):
            result=m.fresh_export(out)
        self.assertTrue(result['passed']);self.assertEqual(len(calls),2)
        self.assertEqual(m.read(out/'artifacts/w05/model-binding.json'),{'id':'new-proof'})
        self.assertEqual(m.read(out/'docs/proof.json'),{'kept':True})
        self.assertEqual(m.read(out/'delivery/export-binding-snapshot.json'),{'id':'new-binding'})

if __name__=='__main__':unittest.main(verbosity=2)
