from pathlib import Path
import importlib.util,unittest
ROOT=Path(__file__).resolve().parents[2]
s=importlib.util.spec_from_file_location('deepseek_launch',ROOT/'tools/w05_deepseek.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class DeepSeekConfigTests(unittest.TestCase):
 def env(self,**extra):return {'FDE_MODEL_URL':'https://api.deepseek.com/chat/completions','FDE_MODEL_NAME':'deepseek-flash','FDE_MODEL_KEY':'synthetic-test-only',**extra}
 def test_existing_official_config_is_reused(self):
  e=m.configured_environment(self.env());self.assertEqual(e['FDE_MODEL_NAME'],'deepseek-flash');self.assertEqual(e['FDE_MODEL_KEY'],'synthetic-test-only')
 def test_explicit_deepseek_profile(self):self.assertEqual(m.configured_environment(self.env())['FDE_MODEL_PROFILE'],'deepseek-low')
 def test_generic_profile_cannot_override_selection(self):self.assertEqual(m.configured_environment(self.env(FDE_MODEL_PROFILE='gateway-json'))['FDE_MODEL_PROFILE'],'deepseek-low')
 def test_no_key_is_an_error(self):
  with self.assertRaisesRegex(ValueError,'DEEPSEEK_KEY_REQUIRED'):m.configured_environment({})
 def test_specific_key_supported(self):self.assertEqual(m.configured_environment({'DEEPSEEK_API_KEY':'synthetic'})['FDE_MODEL_KEY'],'synthetic')
 def test_different_provider_cannot_receive_key(self):
  with self.assertRaisesRegex(ValueError,'DEEPSEEK_OFFICIAL_ENDPOINT_REQUIRED'):m.configured_environment(self.env(FDE_MODEL_URL='https://other.invalid/chat/completions'))
 def test_bad_model_not_silently_replaced(self):
  with self.assertRaisesRegex(ValueError,'DEEPSEEK_MODEL_REQUIRED'):m.configured_environment(self.env(FDE_MODEL_NAME='other-model'))
 def test_current_pro_model_supported(self):self.assertEqual(m.configured_environment(self.env(FDE_MODEL_NAME='deepseek-v4-pro'))['FDE_MODEL_NAME'],'deepseek-v4-pro')
 def test_https_and_no_url_secrets_required(self):
  for u in ['http://api.deepseek.com/chat/completions','https://x:password@api.deepseek.com/chat/completions','https://api.deepseek.com/chat/completions?key=x']:
   with self.subTest(url=u),self.assertRaisesRegex(ValueError,'DEEPSEEK_OFFICIAL_ENDPOINT_REQUIRED'):m.configured_environment(self.env(FDE_MODEL_URL=u))
 def test_input_environment_unchanged(self):
  a=self.env();b=dict(a);m.configured_environment(a);self.assertEqual(a,b)
 def test_finite_output_budget(self):
  e=m.configured_environment(self.env());self.assertEqual((int(e['FDE_MODEL_MAX_TOKENS']),int(e['FDE_MODEL_RETRY_MAX_TOKENS'])),(8192,16384))
 def test_no_auto_action_authorization(self):self.assertNotIn('FDE_ALLOW_ACTIONS',m.configured_environment(self.env()))
if __name__=='__main__':unittest.main()
