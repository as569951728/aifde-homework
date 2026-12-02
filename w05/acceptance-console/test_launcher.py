import os
import unittest
from unittest.mock import patch
import launcher


class LauncherTests(unittest.TestCase):
    def test_restart_does_not_discard_credentials_when_new_terminal_has_none(self):
        with patch.dict(os.environ,{},clear=True),patch('sys.stdin.isatty',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'凭据'):
                launcher.prepare_credentials(restarting=True)

    def test_native_terminal_accepts_key_without_echo_or_file_storage(self):
        with patch.dict(os.environ,{},clear=True),patch('sys.stdin.isatty',return_value=True),patch('getpass.getpass',return_value='test-only-placeholder') as prompt:
            launcher.prepare_credentials(restarting=True)
            self.assertEqual(os.environ['DEEPSEEK_API_KEY'],'test-only-placeholder')
            prompt.assert_called_once()

    def test_existing_model_key_is_reused_without_prompt(self):
        with patch.dict(os.environ,{'FDE_MODEL_KEY':'test-only-existing'},clear=True),patch('getpass.getpass',side_effect=AssertionError('must not request key')):
            launcher.prepare_credentials(restarting=True)
            self.assertEqual(os.environ['FDE_MODEL_KEY'],'test-only-existing')


if __name__=='__main__':unittest.main()
