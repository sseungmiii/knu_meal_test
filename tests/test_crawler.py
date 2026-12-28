import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location('crawler', Path(__file__).resolve().parents[1] / 'get_menu.py')
crawler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crawler)
VALID = '<table><tr><th>월(10/05)</th></tr><tr><td>비빔밥 5,000원</td></tr></table>'
def response(text, status=200):
    return SimpleNamespace(text=text, content=text.encode(), status_code=status)

class CrawlerTests(unittest.TestCase):
    def setUp(self):
        crawler.PROXY_REQUEST_COUNT = 0
        crawler.PROXY_STOP_REASON = None
        crawler.DIRECT_REQUEST_COUNT = 0

    def test_http_200_without_menu_uses_proxy(self):
        with patch.object(crawler, 'SCRAPER_KEY', 'secret'), patch.object(crawler.session, 'get', side_effect=[response('Access denied' * 100), response(VALID)]):
            result = crawler.fetch_html('https://example.invalid')
        self.assertEqual(result.text, VALID)
        self.assertEqual(crawler.PROXY_REQUEST_COUNT, 1)

    def test_proxy_rejection_skips_remaining_proxy_calls_but_allows_direct(self):
        with patch.object(crawler, 'SCRAPER_KEY', 'test-key'), patch.object(
            crawler.session, 'get', side_effect=[response('blocked', 403),
                                                response('rejected', 429), response(VALID)]
        ) as get:
            with self.assertRaisesRegex(RuntimeError, 'direct=http_403, proxy=http_429'):
                crawler.fetch_html('https://example.invalid/1')
            self.assertEqual(crawler.fetch_html('https://example.invalid/2').text, VALID)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(crawler.PROXY_REQUEST_COUNT, 1)

    def test_invalid_proxy_is_not_repeated(self):
        with patch.object(crawler, 'SCRAPER_KEY', 'test-key'), patch.object(
            crawler.session, 'get', side_effect=[response('blocked', 403), response('empty')]
        ) as get:
            with self.assertRaises(RuntimeError):
                crawler.fetch_html('https://example.invalid')
        self.assertEqual(get.call_count, 2)
        self.assertEqual(crawler.PROXY_REQUEST_COUNT, 1)

    def test_source_menu_lines_preserve_original_items(self):
        cell = crawler.BeautifulSoup('<td>닭갈비<br>흰밥<br>김치<br>6,000원</td>', 'html.parser').td
        meal = crawler.parse_cell(cell)[0]
        self.assertEqual(meal['items'], ['닭갈비 흰밥 김치 6,000원'])
        self.assertEqual(meal['item_parts'][meal['items'][0]], ['닭갈비', '흰밥', '김치'])

    def test_empty_table_and_http_error_rejected(self):
        self.assertFalse(crawler.valid_response(response('<table><tr><th>월(10/05)</th></tr></table>')))
        self.assertFalse(crawler.valid_response(response(VALID, 403)))
        self.assertTrue(crawler.valid_response(response(VALID)))

    def test_no_api_key_retries_direct(self):
        with patch.object(crawler, 'SCRAPER_KEY', ''), patch.object(crawler.session, 'get', side_effect=[response('denied', 403), response(VALID)]), patch.object(crawler.time, 'sleep'):
            self.assertEqual(crawler.fetch_html('https://example.invalid').text, VALID)

    def test_failure_preserves_meals_and_returns_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            old = dict(updated_at='2026-09-14 00:46:27', data={'old': {'menu': ['saved']}}, days=['월(09/14)'])
            path.write_text(json.dumps(old), encoding='utf-8')
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(crawler, 'fetch_html', side_effect=RuntimeError('invalid response')), patch.object(crawler, 'crawl_menus', return_value=([], {}, 0, 0)):
                self.assertEqual(crawler.main(), 1)
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['data'], old['data'])
            self.assertEqual(saved['updated_at'], old['updated_at'])
            self.assertEqual(saved['crawl_status'], 'failed')
            self.assertIn('last_checked', saved)

    def test_success_counts_real_menu(self):
        with patch.object(crawler, 'fetch_html', return_value=response(VALID)), patch.object(crawler.time, 'sleep'):
            days, data, successes, items = crawler.crawl_menus({'shop': '35'})
        self.assertEqual((successes, items), (1, 1))
        self.assertEqual(data['shop'][days[0]]['중식']['items'], ['비빔밥 5,000원'])

    def test_official_table_captions_keep_lunch_and_dinner_separate(self):
        html = """
        <table class="tstyle_me"><caption>주간메뉴</caption>
          <thead><tr><th>수 (11/25)</th></tr></thead></table>
        <table class="tstyle_me"><caption>중식</caption>
          <tbody><tr><td><ul class="menu_im">
            <li>파스타<br>(11:00~13:<p>￦ 7,000</p></li>
            <li>라면<br>(13:00~17:00)<p>￦ 2,800</p></li>
          </ul></td></tr></tbody></table>
        <table class="tstyle_me"><caption>석식</caption>
          <tbody><tr><td><ul class="menu_im">
            <li>닭갈비<br>(17:00~19:00)<p>￦ 6,000</p></li>
          </ul></td></tr></tbody></table>
        """
        with patch.object(crawler, 'fetch_html', return_value=response(html)), patch.object(crawler.time, 'sleep'):
            days, data, successes, _ = crawler.crawl_menus({'shop': '35'})
        self.assertEqual(successes, 1)
        day = data['shop'][days[0]]
        self.assertEqual(day['중식']['items'], ['파스타 ￦ 7,000', '라면 ￦ 2,800'])
        self.assertEqual(day['중식']['time'], '')
        self.assertEqual(day['석식']['items'], ['닭갈비 ￦ 6,000'])
        self.assertEqual(day['석식']['time'], '17:00~19:00')

    def test_headers_alone_do_not_count_as_success(self):
        with patch.object(crawler, 'fetch_html', return_value=response('<table><tr><th>월(10/05)</th></tr></table>')), patch.object(crawler.time, 'sleep'):
            _, _, successes, items = crawler.crawl_menus({'shop': '35'})
        self.assertEqual((successes, items), (0, 0))

class DataIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.now = crawler.datetime(2026, 10, 23, 9, tzinfo=crawler.timezone(crawler.timedelta(hours=9)))
        self.weekly = {'금(10/23)': {'중식': {'items': ['비빔밥 5,000원'], 'time': '11:00~13:00'}}}
        self.full_week = {f"{label}(10/{19 + i})": self.weekly['금(10/23)']
                          for i, label in enumerate("월화수목금")}

        self.old = dict(updated_at='2026-10-22 09:00:00', last_checked='2026-10-22 09:00:00',
                        shops=['A', 'B'], days=['금(10/23)'], data={'A': self.weekly, 'B': self.weekly})

    def test_partial_preserves_failed_shop_and_marks_failure(self):
        result = crawler.build_result(self.old, ['A', 'B'], {'A': self.weekly, 'B': {}}, self.now, self.now)
        self.assertEqual(result['crawl_status'], 'partial')
        self.assertEqual(result['data']['B'], self.weekly)
        self.assertEqual(result['shop_status']['B']['status'], 'failed')
        self.assertEqual(result['updated_at'], self.old['updated_at'])

    def test_stale_week_cannot_refresh_timestamp(self):
        stale = {'금(10/16)': self.weekly['금(10/23)']}
        result = crawler.build_result(self.old, ['A', 'B'], {'A': stale, 'B': stale}, self.now, self.now)
        self.assertEqual(result['crawl_status'], 'failed')
        self.assertEqual(result['data'], self.old['data'])
        self.assertEqual(result['updated_at'], self.old['updated_at'])

    def test_unchanged_and_changed_content_timestamps(self):
        result = crawler.build_result(self.old, ['A', 'B'], self.old['data'], self.now, self.now)
        self.assertEqual(result['crawl_status'], 'success')
        self.assertEqual(result['updated_at'], self.old['updated_at'])
        self.assertEqual(result['last_checked'], '2026-10-23 09:00:00')
        changed = {'금(10/23)': {'중식': {'items': ['새 메뉴 6,000원']}}}
        result = crawler.build_result(self.old, ['A', 'B'], {'A': changed, 'B': self.weekly}, self.now, self.now)
        self.assertEqual(result['updated_at'], '2026-10-23 09:00:00')

    def test_removed_shop_is_visible_as_failed(self):
        result = crawler.build_result(self.old, ['A'], {'A': self.weekly}, self.now, self.now)
        self.assertIn('B', result['shops'])
        self.assertEqual(result['crawl_status'], 'partial')

    def test_short_week_year_boundary_and_wrong_weekday(self):
        target = crawler.datetime(2027, 1, 1)
        self.assertTrue(crawler.valid_week(['목(12/31)', '금(01/01)'], target))
        self.assertFalse(crawler.valid_week(['금(12/31)'], target))
        self.assertFalse(crawler.valid_week(['금(10/16)'], self.now))
        self.assertFalse(crawler.valid_week([], self.now))

    def test_atomic_replace_failure_keeps_original_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            path.write_text(json.dumps(self.old), encoding='utf-8')
            before = path.read_bytes()
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(crawler.os, 'replace', side_effect=OSError('disk error')):
                with self.assertRaises(OSError):
                    crawler.atomic_save({'data': 'replacement'})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_partial_main_returns_error_and_saves_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(crawler, 'fetch_html', side_effect=RuntimeError('offline')), patch.object(crawler, 'crawl_menus', return_value=(['금(10/23)'], {'A': self.weekly, 'B': {}}, 1, 1)), patch.object(crawler, 'DEFAULT_SHOPS', {'A': '35', 'B': '36'}), patch.object(crawler, 'datetime') as clock:
                clock.now.return_value = self.now
                self.assertEqual(crawler.main(), 1)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['crawl_status'], 'partial')

    def test_registered_week_skips_new_days_and_sunday_without_touching_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            cached = dict(self.old, crawl_status='success', days=list(self.full_week),
                          data={'A': self.full_week, 'B': self.full_week})
            path.write_text(json.dumps(cached), encoding='utf-8')
            before = path.read_bytes()
            with patch.object(crawler, 'DEFAULT_SHOPS', {'A': '35', 'B': '36'}), patch.object(
                crawler, 'JSON_PATH', str(path)
            ), patch.object(crawler, 'datetime') as clock, patch.object(
                crawler, 'fetch_html'
            ) as fetch, patch.object(crawler, 'crawl_menus') as crawl:
                for day in (23, 24, 25):
                    clock.now.return_value = self.now.replace(day=day)
                    self.assertEqual(crawler.main(0), 0)
                clock.now.return_value = self.now.replace(day=26)
                self.assertFalse(crawler.registered_week(cached, clock.now.return_value))
                fetch.assert_not_called()
                crawl.assert_not_called()
            self.assertEqual(path.read_bytes(), before)

    def test_scheduled_retries_only_request_pending_and_stop_after_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            incomplete = {day: meals for day, meals in self.full_week.items() if day != '월(10/19)'}
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(
                crawler, 'DEFAULT_SHOPS', {'A': '35', 'B': '36'}
            ), patch.object(crawler, 'datetime') as clock, patch.object(
                crawler, 'fetch_html', return_value=response(VALID)
            ) as fetch, patch.object(crawler, 'crawl_menus') as crawl:
                clock.now.return_value = self.now.replace(hour=6)
                crawl.return_value = ([], {'A': self.full_week, 'B': incomplete}, 2, 2)
                self.assertEqual(crawler.main(0), 1)
                self.assertEqual(json.loads(path.read_text(encoding='utf8'))['collection']['pending'], ['B'])
                clock.now.return_value = self.now.replace(hour=7)
                crawl.return_value = ([], {'B': self.full_week}, 1, 1)
                self.assertEqual(crawler.main(1), 0)
                self.assertEqual(crawl.call_args.args[0], {'B': '36'})
                self.assertEqual(crawler.main(2), 0)
                self.assertEqual(crawl.call_count, 2)
                fetch.assert_called_once()
                saved = json.loads(path.read_text(encoding='utf8'))
                self.assertEqual(saved['shop_status']['A']['last_checked'], '2026-10-23 06:00:00')
                self.assertEqual(saved['collection']['pending'], [])

    def test_empty_official_week_is_not_a_proxy_failure_and_rechecks_only_next_day(self):
        header = ''.join(f'<th>{day}</th>' for day in self.full_week)
        table = f'<table class="tstyle_me tac"><caption>주간메뉴</caption><thead><tr><th>분류</th>{header}</tr></thead></table>'
        filled = table + '<table><caption>중식</caption><tr>' + '<td>비빔밥 5,000원</td>' * 5 + '</tr></table>'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(
                crawler, 'DEFAULT_SHOPS', {'A': '35', 'B': '86'}
            ), patch.object(crawler, 'datetime') as clock, patch.object(
                crawler, 'SCRAPER_KEY', 'fake'
            ), patch.object(crawler.time, 'sleep'), patch.object(
                crawler.session, 'get', side_effect=[response(filled), response(table), response(filled)]
            ) as get:
                clock.now.return_value = self.now
                self.assertEqual(crawler.main(0), 0)
                saved = json.loads(path.read_text(encoding='utf8'))
                self.assertEqual(saved['crawl_status'], 'success')
                self.assertEqual(saved['collection']['pending'], [])
                self.assertEqual(saved['shop_status']['B']['status'], 'unregistered')
                self.assertFalse(any(saved['data']['B'].values()))
                self.assertEqual(crawler.main(1), 0)
                self.assertEqual(get.call_count, 2)
                clock.now.return_value = self.now.replace(day=24)
                self.assertEqual(crawler.main(0), 0)
                self.assertEqual(get.call_count, 3)
                self.assertTrue(get.call_args.args[0].endswith('shop_sqno=86'))
                self.assertEqual(crawler.PROXY_REQUEST_COUNT, 0)
                self.assertEqual(json.loads(path.read_text(encoding='utf8'))['shop_status']['B']['status'], 'success')

    def test_unregistered_does_not_mask_network_failure(self):
        blank = {day: {} for day in self.full_week}
        data = {'A': self.full_week, 'B': blank, 'C': {}}
        result = crawler.build_result({}, list(data), data, self.now, self.now, unregistered={'B'})
        self.assertEqual(result['crawl_status'], 'partial')
        self.assertEqual(result['shop_status']['C']['status'], 'failed')
        self.assertEqual(result['shop_status']['B']['status'], 'unregistered')

    def test_wrong_week_or_nonempty_unpriced_table_is_not_unregistered(self):
        table = '<table class="tstyle_me"><caption>주간메뉴</caption><thead><tr><th>금(10/23)</th></tr></thead></table>'
        self.assertFalse(crawler.valid_response(response(table, 403), self.now))
        self.assertFalse(crawler.valid_response(response(table), self.now.replace(day=30)))
        self.assertFalse(crawler.valid_response(response(table + '<table><tr><td>돈가스</td></tr></table>'), self.now))

    def test_missing_same_date_meal_is_not_dropped(self):
        old = {'금(10/23)': {**self.weekly['금(10/23)'], '석식': {'items': ['저녁']}}}
        self.assertEqual(crawler.missing_meals(self.weekly, old, self.now), {'석식'})
        self.assertEqual(crawler.missing_meals({}, {}, self.now.replace(day=24)), set())

    def test_save_error_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'menu.json'
            with patch.object(crawler, 'JSON_PATH', str(path)), patch.object(crawler, 'fetch_html', side_effect=RuntimeError('offline')), patch.object(crawler, 'crawl_menus', return_value=([], {}, 0, 0)), patch.object(crawler, 'atomic_save', side_effect=OSError('disk error')):
                self.assertEqual(crawler.main(), 1)


if __name__ == '__main__':
    unittest.main()
