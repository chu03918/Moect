"""Recent-year integration, using synthetic shards and an isolated profile."""
from contextlib import closing
from datetime import datetime
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from core import annual_period, mcp_annual
from core.annual_period import AnnualPeriod
from core.data import Archive
from core.plugin_access import GROUP_REPORT, Offer
from core.service import Service, options_from
from tests.test_annual import SESSION, Wx4Data, synthetic_library
from wx4 import WECHAT_TIME_ZONE


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 2, 18, 6, 53, tzinfo=WECHAT_TIME_ZONE)
FROM = int(NOW.replace(year=2026).timestamp())
TO = int(NOW.timestamp())
requires_group = unittest.skipUnless(find_spec('core.group_report') is not None,
                                    'Group engine not included in this checkout')


class AnnualPeriodTests(unittest.TestCase):
    def test_leap_day_and_exact_export_seconds(self):
        clock = datetime(2024, 2, 29, 10, 52, 54, tzinfo=WECHAT_TIME_ZONE)
        with patch.object(annual_period, '_now', return_value=clock):
            period = AnnualPeriod.rolling()
        self.assertEqual(period.info['start'], '2023-02-28')
        self.assertEqual(period.info['end'], '2024-02-29')
        self.assertEqual(period.info['to'] - period.info['from'], 366 * 86400)
        exact = options_from(dict(start='2023-02-28T10:52:54', end='2024-02-29T10:52:54'))
        minutes = options_from(dict(start='2023-02-28T10:52', end='2024-02-29T10:52'))
        self.assertEqual((exact['start'], exact['end']), (period.bounds['start'], period.bounds['end']))
        self.assertEqual(exact['start'] - minutes['start'], 54)
        self.assertEqual(minutes['end'] - exact['end'], 5)
        self.assertEqual(int(AnnualPeriod.calendar(2024).bounds['end']) + 1,
                         AnnualPeriod.calendar(2025).bounds['start'])


class AnnualRollingTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(annual_period, '_now', return_value=NOW))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.svc = svc = Service(ROOT/'ui', self.root/'state')
        self.addCleanup(svc.shutdown)
        svc.library = svc.config['library'] = synthetic_library(self.root/'db')
        self.scope = svc.state()['session_scope']
        svc.settings(dict(annual_enabled=True))
        svc.sessions()
        svc.call('set_sessions_hidden', dict(scope=self.scope, hidden=True, sessions=['hidden']))
        svc.config['export_dir'] = str(self.root/'out')

    def enable_group(self):
        access = self.svc.plugins.access
        access._server_clock = time.time(), time.time(), time.monotonic()
        access.offer = Offer(1, int(time.time()) + 3600, frozenset([GROUP_REPORT]))
        self.svc.settings(dict(group_annual_enabled=True))

    def add(self, uid, times, kind=1, text='hello'):
        with closing(sqlite3.connect(self.root/'db/message/message_1.db')) as db, db:
            db.executemany(f'INSERT INTO "{Wx4Data.msg_table_for(uid)}" VALUES (?,?,?,?,?,?,?,NULL,NULL)',
                           [(i, str(i), kind, i, i % 2 + 1, stamp, text)
                            for i, stamp in enumerate(times, 700)])

    def choices(self):
        return self.svc.call('annual_options', dict(scope=self.scope, includeRolling=True))

    def report(self, mode):
        uid = {'pair':'friend', 'group':SESSION}.get(mode)
        return self.svc.call('annual_report', dict(scope=self.scope, year=0, rolling=True, mode=mode, session=uid))

    def test_personal_and_pair_bounds_and_frozen_html(self):
        self.check_bounds_and_export(('personal', 'pair'))

    @requires_group
    def test_group_bounds_and_frozen_html(self):
        self.enable_group()
        self.check_bounds_and_export(('group',))

    def check_bounds_and_export(self, modes):
        for uid in ('friend', SESSION, 'hidden'):
            self.add(uid, [FROM-.01, FROM, TO, TO+.99, TO+1])
        expected = {'start':'2026-01-02', 'end':'2027-01-02', 'from':FROM, 'to':TO}
        with patch.object(Archive, 'messages', side_effect=AssertionError('read message body')):
            choices = self.choices()
        self.assertEqual(choices['rolling'], expected)
        self.assertEqual(choices['years'][-1], 0)
        self.assertEqual(choices['friends'][0]['years'][-1], 0)
        if 'group' in modes:
            self.assertEqual(choices['groups'][0]['years'][-1], 0)
        self.assertNotIn('hidden', str(choices))
        reports = {mode:self.report(mode) for mode in modes}
        for mode, report in reports.items():
            self.assertEqual(report['year'], 0)
            self.assertEqual(report['range'], expected)
            self.assertEqual(report['total'], 6 if mode == 'personal' else 3)
            if mode == 'group':
                self.assertIn('最近一年', report['pages'])
                self.assertIn('2026.01.02 — 2027.01.02', report['pages'])
                self.assertIn('data-d="2027-01-02"', report['pages'])
            else:
                factor = 2 if mode == 'personal' else 1
                self.assertEqual(report['months'], [factor] + [0] * 11 + [2 * factor])
                self.assertEqual(report['days'], {'2026-01-02':factor, '2027-01-02':factor*2})
                self.assertEqual(report['monthlyFriends'][0]['count'], 1)
                self.assertEqual(report['monthlyFriends'][-1]['count'], 2)
                self.assertIsNone(report['bonds']['quieter'])
        self.clock.return_value = NOW.replace(year=2028, day=3)
        self.assertNotIn(0, self.choices()['years'])
        shutil.copytree(ROOT/'frontend/src/annual', self.root/'ui-qce/annual')
        self.svc.assets = self.root/'ui'
        for mode, report in reports.items():
            title = {'personal':'个人年报','pair':'双人年报 - 同事','group':'群聊年报 - 测试群'}[mode]
            request = dict(scope=self.scope, reportId=report['reportId'])
            saved = self.svc.call('annual_export', request)
            self.assertEqual(saved['name'], f'最近一年（2026-01-02 至 2027-01-02）{title}.html')
            job = self.svc.state()['tasks'][0]
            self.assertEqual(job['title'], saved['name'])
            page = self.svc.task_file(job['id']).read_text(encoding='utf-8')
            raw = page.split('<script type="application/json" id="data">')[1].split('</script>')[0]
            self.assertEqual(json.loads(raw)['report']['range'], expected)
            self.assertNotIn(SESSION, raw)

    def test_personal_and_pair_reports_do_not_load_group_engine(self):
        self.add('friend', [FROM, TO])
        self.svc.settings(dict(group_annual_enabled=False))
        with patch.dict(sys.modules, {'core.group_report':None}):
            self.assertNotIn('groups', self.choices())
            for mode in ('personal', 'pair'):
                self.assertEqual(self.report(mode)['total'], 2)
            with self.assertRaisesRegex(ValueError, '启用'):
                self.report('group')

    def test_event_only_and_ambiguous_rows_stay_separate(self):
        self.add(SESSION, [FROM], 10000, '你修改群名为“刚成立”')
        self.add('friend', [FROM], 49, '<msg><appmsg><type>62</type><title>甲拍了拍乙</title><pat/></appmsg></msg>')
        self.add('hidden', [TO])
        self.add('friend', [FROM-1, TO+1])
        options = self.choices()
        self.assertNotIn(0, options['years'])
        self.assertNotIn(0, options['friends'][0]['years'])
        self.assertEqual(self.report('personal')['total'], 0)
        with self.assertRaises(ValueError):
            self.svc.call('annual_report', dict(mode='personal', scope=self.scope, year=2026, rolling=True))

    @requires_group
    def test_group_events_alone_can_enable_rolling_choice(self):
        self.enable_group()
        self.add(SESSION, [FROM], 10000, '你修改群名为“刚成立”')
        options = self.choices()
        self.assertIn(0, options['groups'][0]['years'])
        self.assertNotIn(0, options['years'])
        self.assertTrue(self.report('group')['hasEvents'])

    def test_mcp_respects_selection_and_uses_real_calendar_dates(self):
        self.check_mcp_dates(('personal', 'pair'))

    @requires_group
    def test_group_mcp_uses_real_calendar_dates(self):
        self.check_mcp_dates(('group', 'timeline'))

    def check_mcp_dates(self, modes):
        self.add('friend', [FROM-1, FROM, TO])
        self.add(SESSION, [TO, TO+1])
        with closing(Archive(self.svc.library)) as archive:
            for mode in modes:
                uid = SESSION if mode in ('group', 'timeline') else 'friend'
                visible = [dict(username=uid, display='示例')]
                result = mcp_annual.report(archive, visible, mode, 0, uid)
                self.assertEqual(result['total'], 1 if uid == SESSION else 2)
                self.assertEqual(result['range']['from'], FROM)
                self.assertEqual(result['range']['to'], TO)
                self.assertNotIn('username', str(result))
