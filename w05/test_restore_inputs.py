import hashlib
import tempfile
import unittest
from pathlib import Path
from restore_inputs import restore


class RestoreTests(unittest.TestCase):
    def test_exact_local_input_and_idempotency(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source';source.mkdir();(source/'sample.json').write_text('{}')
            items={'data/sample.json':{'source':'sample.json','sha256':hashlib.sha256(b'{}').hexdigest()}}
            self.assertEqual(restore(source,root/'dest',items),1)
            self.assertEqual((root/'dest/data/sample.json').read_bytes(),b'{}')
            self.assertEqual(restore(source,root/'dest',items),0)

    def test_mismatched_source_aborts_before_writing(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source';source.mkdir();(source/'a').write_bytes(b'good');(source/'b').write_bytes(b'bad')
            items={x:{'source':x,'sha256':hashlib.sha256(b'good').hexdigest()} for x in ['a','b']}
            with self.assertRaises(ValueError):restore(source,root/'dest',items)
            self.assertFalse((root/'dest').exists())

    def test_existing_different_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source';source.mkdir();(source/'a').write_bytes(b'good');dest=root/'dest';dest.mkdir();(dest/'a').write_bytes(b'keep')
            with self.assertRaises(ValueError):restore(source,dest,{'a':{'source':'a','sha256':hashlib.sha256(b'good').hexdigest()}})
            self.assertEqual((dest/'a').read_bytes(),b'keep')

    def test_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with self.assertRaises(ValueError):restore(root,root/'dest',{'../escape':{'source':'a','sha256':'x'}})


if __name__=='__main__':unittest.main()
