import time
from test_desk import Fixture
import instagram_policy as policy
import platforms

class AuthReviewTests(Fixture):
    def test_login_failure_does_not_block_other_jobs(self):
        for error in ('HTTP Error 401: Unauthorized','login_required','AuthenticationError: login required','Instagram authentication required: the browser was redirected to login.'):
            category,_=platforms.failure_kind(error)
            self.assertEqual(category,'auth')
            self.assertIsNone(policy.failure(self.desk,category,error))
            self.assertFalse(self.desk.get_setting('instagram_review_required',False))
    def test_real_challenge_still_holds_platform(self):
        for error in ('challenge_required','checkpoint_required','Instagram challenge_required: redirected to verification'):
            category,_=platforms.failure_kind(error)
            self.assertIsNotNone(policy.failure(self.desk,category,error))
            self.assertTrue(self.desk.get_setting('instagram_review_required'))
    def test_cookie_replacement_keeps_rate_limit_and_pacing(self):
        self.desk.set_setting('instagram_review_required',True)
        self.desk.set_setting('instagram_cooldown_until',time.time()+1000)
        self.desk.set_setting('instagram_next_start',time.time()+200)
        before=self.desk.get_setting('instagram_cooldown_until')
        policy.session_replaced(self.desk,'instagram')
        self.assertFalse(self.desk.get_setting('instagram_review_required'))
        self.assertEqual(self.desk.get_setting('instagram_cooldown_until'),before)
        self.assertGreater(self.desk.get_setting('instagram_next_start'),time.time())
    def test_legacy_auth_hold_migration(self):
        jid=self.desk.add_jobs({'urls':['https://instagram.com/p/fixture/']})['ids'][0]
        self.desk.update_job(jid,status='error',error_kind='auth',last_error='login_required')
        self.desk.set_setting('instagram_review_required',True)
        policy.migrate_auth_review(self.desk)
        self.assertFalse(self.desk.get_setting('instagram_review_required'))
        self.assertEqual(self.desk.job(jid)['status'],'error')
