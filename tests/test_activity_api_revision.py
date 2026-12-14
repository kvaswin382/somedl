from unittest.mock import patch
from test_desk import Fixture
import instagram_fallback as fallback

class ApiRevisionTests(Fixture):
    def test_saved_keys_masked_in_state(self):
        self.desk.set_setting('instagram_rapidapi_keys','secret-key-1234\nsecond-secret-5678')
        settings=self.desk.snapshot()['settings']
        self.assertEqual(settings['instagram_rapidapi_saved_keys'],['••••1234','••••5678'])
        self.assertEqual(settings['instagram_rapidapi_keys'],'')
    def test_browser_setup_failure_reaches_api_once(self):
        spec={'url':'https://instagram.com/p/fixture/','state':str(self.desk.state),'dest':str(self.desk.root),'args':[], 'settings':{'instagram_rapidapi_mode':'fallback','instagram_rapidapi_keys':'fixture-key'}}
        with patch.object(fallback,'execute',return_value=(1,'primary failed')),patch.object(fallback,'Session',side_effect=ValueError('session setup failed')),patch('instagram_rapidapi.download',return_value=0) as api:
            self.assertEqual(fallback.run(spec),0);api.assert_called_once()
    def test_api_failure_is_not_repeated(self):
        spec={'url':'https://instagram.com/p/fixture/','state':str(self.desk.state),'dest':str(self.desk.root),'args':[], 'settings':{'instagram_rapidapi_mode':'fallback','instagram_rapidapi_keys':'fixture-key'}}
        with patch.object(fallback,'execute',return_value=(1,'login_required')),patch('instagram_rapidapi.download',side_effect=ValueError('provider denied')) as api:
            with self.assertRaisesRegex(ValueError,'provider denied'):fallback.run(spec)
            api.assert_called_once()
