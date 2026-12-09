"""Instagram night mode: window, rolling cap, spread-out random gaps, escalating halts."""
import collections
import datetime
import statistics
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from test_desk import Fixture
import instagram_fallback as fallback
import instagram_policy as policy

IST = ZoneInfo('Asia/Kolkata')


def ist(day, hour, minute=0):
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=IST).timestamp()


def assert_irregular(case, gaps):
    """No machine-regular rhythm: real spread, and no single gap value dominating."""
    case.assertGreater(statistics.pstdev(gaps) / statistics.mean(gaps), 0.25)
    case.assertLess(collections.Counter(round(g) for g in gaps).most_common(1)[0][1] / len(gaps), 0.10)


class NightMode(Fixture):
    def setUp(self):
        super().setUp()
        self.desk.set_setting('instagram_night_mode', True)
        policy.reset_cache()

    def at(self, stamp):
        policy.reset_cache()
        return patch('instagram_policy.time.time', return_value=stamp)

    # ---- window -------------------------------------------------------------
    def test_overnight_window_open_and_closed(self):
        cases = [((9, 22, 59), False), ((9, 23, 0), True), ((10, 0, 30), True),
                 ((10, 6, 29), True), ((10, 6, 30), False), ((10, 14, 0), False)]
        for (d, h, m), expected in cases:
            with self.subTest(day=d, hour=h, minute=m):
                self.assertEqual(policy.window(self.desk, ist(d, h, m))[0], expected)

    def test_closed_window_reports_next_opening(self):
        is_open, _, opens = policy.window(self.desk, ist(9, 14))
        self.assertFalse(is_open)
        self.assertEqual(opens, ist(9, 23))
        is_open, left, opens = policy.window(self.desk, ist(10, 5))
        self.assertTrue(is_open)
        self.assertEqual(opens, ist(9, 23))
        self.assertAlmostEqual(left, 5400, delta=1)

    def test_same_day_window_and_always_open(self):
        self.desk.set_setting('instagram_window_start', '01:00')
        self.desk.set_setting('instagram_window_end', '05:00')
        self.assertTrue(policy.window(self.desk, ist(9, 2))[0])
        self.assertFalse(policy.window(self.desk, ist(9, 6))[0])
        self.assertEqual(policy.window(self.desk, ist(9, 6))[2], ist(10, 1))
        self.desk.set_setting('instagram_window_end', '01:00')
        self.assertTrue(policy.window(self.desk, ist(9, 6))[0])

    # ---- eligibility ----------------------------------------------------------
    def test_daytime_is_ineligible_and_first_start_is_jittered(self):
        stamp = ist(9, 14)
        with self.at(stamp):
            self.assertFalse(policy.eligible(self.desk, {}))
            first = self.desk.get_setting('instagram_next_start')
        self.assertGreaterEqual(first, ist(9, 23) + 60)
        self.assertLessEqual(first, ist(9, 23) + 1500)
        with self.at(ist(9, 23, 0) + 5):
            self.assertFalse(policy.eligible(self.desk, {}))          # still inside the jitter
        with self.at(first + 1):
            self.assertTrue(policy.eligible(self.desk, {}))
        # threads is untouched by the Instagram window
        with self.at(stamp):
            self.assertTrue(policy.eligible(self.desk, {}, 'threads'))

    def test_rolling_daily_cap_counts_starts_and_ages_out(self):
        self.desk.set_setting('instagram_daily_cap', 10)
        now = ist(10, 1)
        self.desk.set_setting('instagram_starts', [now - 60 * i for i in range(1, 11)])
        with self.at(now):
            self.assertFalse(policy.eligible(self.desk, {}))
        # Eleven hours later the oldest ones are still inside 24 h; 24 h later all are gone.
        with self.at(now + 86400 + 700):
            self.assertTrue(policy.window(self.desk, now + 86400 + 700)[0])
            self.assertEqual(len(policy._recent(self.desk, 'instagram_starts')), 0)

    def test_daily_cap_is_clamped_to_300(self):
        self.desk.set_setting('instagram_daily_cap', 9999)
        self.assertEqual(policy.daily_cap(self.desk), 300)

    # ---- escalating halts -----------------------------------------------------
    def test_rate_limit_halts_for_hours_then_escalates(self):
        base = ist(10, 1)
        with self.at(base):
            policy.failure(self.desk, 'rate_limit', 'HTTP 429 Too Many Requests')
            self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 6 * 3600)
        with self.at(base + 3600):
            self.assertFalse(policy.eligible(self.desk, {}))
        with self.at(base + 2 * 86400):
            policy.failure(self.desk, 'rate_limit', 'feedback_required')
            self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 2 * 86400 + 24 * 3600)
        with self.at(base + 3 * 86400):
            policy.failure(self.desk, 'rate_limit', 'please wait a few minutes')
            self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 3 * 86400 + 48 * 3600)
        # A quiet week resets the ladder.
        with self.at(base + 20 * 86400):
            policy.failure(self.desk, 'rate_limit', '429')
            self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 20 * 86400 + 6 * 3600)

    def test_verification_needs_review_and_also_rests(self):
        base = ist(10, 1)
        with self.at(base):
            label = policy.failure(self.desk, 'challenge', 'checkpoint_required')
        self.assertIn('verification', label)
        self.assertTrue(self.desk.get_setting('instagram_review_required'))
        self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 6 * 3600)

    def test_threads_failures_do_not_touch_instagram_halt(self):
        policy.failure(self.desk, 'rate_limit', '429', 'threads')
        self.assertEqual(self.desk.get_setting('instagram_halt_until', 0), 0)

    def test_consecutive_failures_halt_but_unavailable_posts_do_not_count(self):
        base = ist(10, 1)
        with self.at(base):
            for _ in range(10):
                policy.failure(self.desk, 'unsupported', '404 not found')
            self.assertEqual(self.desk.get_setting('instagram_halt_until', 0), 0)
            for _ in range(3):
                self.assertIsNone(policy.failure(self.desk, 'transient', 'timed out'))
            self.assertEqual(self.desk.get_setting('instagram_halt_until', 0), 0)
            policy.failure(self.desk, 'transient', 'timed out')
            self.assertEqual(self.desk.get_setting('instagram_halt_until'), base + 3 * 3600)

    def test_success_clears_failure_streak(self):
        with patch('server.validate_url'):
            jid = self.desk.add_jobs({'urls': ['https://www.instagram.com/p/ok/']})['ids'][0]
        for _ in range(3):
            policy.failure(self.desk, 'transient', 'timed out')
        self.desk.update_job(jid, status='done')
        policy.finish(self.desk, 'instagram', jid)
        self.assertEqual(self.desk.get_setting('instagram_fail_streak'), 0)

    # ---- gaps -----------------------------------------------------------------
    def test_gap_is_random_bounded_and_scaled_to_the_remaining_window(self):
        with patch('server.validate_url'):
            self.desk.add_jobs({'urls': [f'https://www.instagram.com/p/n{i}/' for i in range(250)]})
        with self.at(ist(10, 0)):                       # 6.5 h left, 250 waiting
            gaps = [policy.next_gap(self.desk) for _ in range(600)]
        self.assertGreaterEqual(min(gaps), 35)
        self.assertLessEqual(max(gaps), 1800)
        assert_irregular(self, gaps)
        self.assertGreater(statistics.mean(gaps), 60)                        # not a burst
        self.assertLess(statistics.mean(gaps), 150)                          # still fits the night

    def test_small_queue_is_not_stretched_beyond_ten_minutes(self):
        with patch('server.validate_url'):
            self.desk.add_jobs({'urls': ['https://www.instagram.com/p/one/', 'https://www.instagram.com/p/two/']})
        with self.at(ist(10, 0)):
            self.assertLessEqual(max(policy.next_gap(self.desk) for _ in range(300)), 600 * 1.45 + 420)

    def test_legacy_gap_when_night_mode_is_off(self):
        self.desk.set_setting('instagram_night_mode', False)
        with patch('instagram_policy.random.randint', return_value=200) as rng:
            self.assertEqual(policy.next_gap(self.desk), 200)
            rng.assert_called_once_with(120, 300)

    def test_one_retry_by_default(self):
        self.assertEqual(policy.retry_limit(self.desk), 1)
        self.desk.set_setting('instagram_max_attempts', 1)
        self.assertEqual(policy.retry_limit(self.desk), 0)

    # ---- the scheduler itself -----------------------------------------------------
    def test_media_tick_waits_for_the_window_and_records_starts(self):
        with patch('server.validate_url'):
            self.desk.add_jobs({'urls': ['https://www.instagram.com/p/a/']})
        try:
            with self.at(ist(10, 14)), patch('server.threading.Thread.start'):
                self.desk.media_tick()
            self.assertEqual(self.desk.workers, {})
            go = self.desk.get_setting('instagram_next_start') + 5
            with self.at(go), patch('server.threading.Thread.start'):
                self.desk.media_tick()
            self.assertEqual(len(self.desk.workers), 1)
            self.assertEqual(len(policy._recent(self.desk, 'instagram_starts')), 1)
        finally:
            self.desk.workers.clear()

    def test_snapshot_shows_halt_as_cooldown(self):
        with self.at(ist(10, 1)):
            policy.failure(self.desk, 'rate_limit', '429')
        self.assertEqual(self.desk.snapshot()['instagram_policy']['cooldown_until'],
                         self.desk.get_setting('instagram_halt_until'))

    def test_full_night_simulation_300_posts(self):
        """300 queued posts, 25 s per post. Never more than 250 per 24 h, only inside the window."""
        with patch('server.validate_url'):
            ids = self.desk.add_jobs({'urls': [f'https://www.instagram.com/p/sim{i}/' for i in range(300)]})['ids']
        clock = ist(9, 14)
        pending, starts = list(ids), []
        with patch('instagram_policy.time.time', side_effect=lambda: clock):
            policy.reset_cache()
            while pending and clock < ist(9, 14) + 3 * 86400:
                if policy.eligible(self.desk, {}):
                    jid = pending.pop(0)
                    starts.append(clock)
                    policy.mark_start(self.desk)
                    clock += 25
                    self.desk.update_job(jid, status='done')
                    policy.finish(self.desk, 'instagram', jid)
                else:
                    # A real tick loop wakes every second; jump straight to the scheduled start.
                    wake = self.desk.get_setting('instagram_next_start', 0)
                    clock = wake + 1 if wake > clock else clock + 20
        self.assertFalse(pending, 'all 300 should finish within three nights')
        first_night = [t for t in starts if t < ist(10, 14)]
        for stamp in starts:
            self.assertTrue(policy.window(self.desk, stamp)[0], datetime.datetime.fromtimestamp(stamp, IST))
        self.assertLessEqual(len(first_night), 250)
        self.assertGreaterEqual(len(first_night), 200)
        self.assertGreaterEqual(first_night[0], ist(9, 23) + 60)
        gaps = [b - a for a, b in zip(first_night, first_night[1:])]
        self.assertGreaterEqual(min(gaps), 35 + 25)
        assert_irregular(self, gaps)
        print('\n  night 1: %d posts, %s -> %s, gap min/median/max = %d/%d/%d s' % (
            len(first_night), datetime.datetime.fromtimestamp(first_night[0], IST).strftime('%H:%M'),
            datetime.datetime.fromtimestamp(first_night[-1], IST).strftime('%H:%M'),
            min(gaps), statistics.median(gaps), max(gaps)))


class FallbackBudget(Fixture):
    def spec(self, **extra):
        dest = self.base / 'dest'
        dest.mkdir(exist_ok=True)
        return {'args': ['x'], 'url': 'https://www.instagram.com/p/AbC/', 'dest': str(dest), 'state': str(self.base / 'state'),
                'cookie': '', 'settings': {}, 'enabled': True, 'mode': '', 'username': '', 'quality': 'best',
                'container': 'mp4', 'images_only': False, 'published': False, **extra}

    def test_deleted_or_private_post_never_opens_a_browser(self):
        with patch.object(fallback, 'execute', return_value=(1, 'ERROR: HTTP Error 404: Not Found')), \
                patch('instagram_browser.discover') as discover:
            with self.assertRaisesRegex(ValueError, '404 not found'):
                fallback.run(self.spec(browser_ok=True))
            discover.assert_not_called()

    def test_exhausted_browser_budget_makes_no_more_requests(self):
        with patch.object(fallback, 'execute', return_value=(1, 'ERROR: something odd')), \
                patch('instagram_browser.discover') as discover:
            with self.assertRaisesRegex(ValueError, 'budget is used up'):
                fallback.run(self.spec(browser_ok=False))
            discover.assert_not_called()

    def test_browser_budget_is_rationed_per_24_hours(self):
        self.desk.set_setting('instagram_browser_daily_cap', 2)
        self.assertTrue(policy.browser_allowed(self.desk))
        policy.note_browser(self.desk)
        policy.note_browser(self.desk)
        self.assertFalse(policy.browser_allowed(self.desk))
        with patch('instagram_policy.time.time', return_value=time.time() + 86500):
            self.assertTrue(policy.browser_allowed(self.desk))


class EndToEnd(Fixture):
    """Drive the real Desk.run_job failure path (layout 1 = the engine command runs directly)."""

    def run_failing(self, message):
        import sys
        with patch('server.validate_url'):
            jid = self.desk.add_jobs({'urls': ['https://instagram.com/p/test/']})['ids'][0]
        prefs = self.desk.platform_settings()
        prefs['instagram']['require_cookies'] = False
        self.desk.set_setting('platforms', prefs)
        self.desk.update_job(jid, layout=1)
        self.desk.workers[jid] = object()
        command = [sys.executable, '-c', "print(%r);raise SystemExit(1)" % message]
        with patch('server.validate_url'), patch('server.build_command', return_value=command):
            self.desk.run_job(self.desk.job(jid))
        return jid

    def test_transient_failure_is_retried_once_then_stops(self):
        self.desk.set_setting('instagram_night_mode', True)
        jid = self.run_failing('Connection reset by peer')
        self.assertEqual(self.desk.job(jid)['status'], 'retry')            # one retry...
        self.desk.update_job(jid, status='queued', next_try=0)
        self.desk.workers[jid] = object()
        import sys
        with patch('server.validate_url'), patch('server.build_command',
                                                  return_value=[sys.executable, '-c', "print('Connection reset by peer');raise SystemExit(1)"]):
            self.desk.run_job(self.desk.job(jid))
        self.assertEqual(self.desk.job(jid)['status'], 'error')            # ...never a third request

    def test_rate_limit_stops_the_whole_queue_for_hours(self):
        self.desk.set_setting('instagram_night_mode', True)
        before = time.time()
        self.run_failing('HTTP 429 Too Many Requests')
        self.assertGreaterEqual(self.desk.get_setting('instagram_halt_until'), before + 6 * 3600 - 5)
        self.assertGreater(self.desk.get_setting('instagram_next_start'), before)     # finish() still paced it
        with patch('server.validate_url'):
            self.desk.add_jobs({'urls': ['https://instagram.com/p/another/']})
        with patch('server.threading.Thread.start'):
            self.desk.media_tick()
        self.assertEqual(self.desk.workers, {})

    def test_a_browser_start_marker_is_counted_only_for_instagram(self):
        with patch('server.validate_url'):
            ig, yt = [self.desk.add_jobs({'urls': [u]})['ids'][0] for u in ('https://instagram.com/p/x/', 'https://www.youtube.com/watch?v=a')]
        for jid in (ig, yt):
            self.desk.consume(__import__('io').BytesIO(b'ZEDENGINE browser\n'), jid)
        self.assertEqual(len(policy._recent(self.desk, 'instagram_browser_uses')), 1)
