"""Offline Windows portable upgrades with temporary profiles and a test issuer."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from Cryptodome.PublicKey import ECC

from core import paths, plugin_access
from core.online_protocol import sign_feed
from core.service import Service


@unittest.skipUnless(sys.platform == 'win32', 'Windows user profile and DPAPI')
class PortableEntitlements(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.local = self.home/'AppData'/'Local'
        self.current = self.local/'Moect'
        self.legacy = self.local/'WeChatExporter'
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': str(self.local), 'USERPROFILE': str(self.home)}))
        self.enterContext(patch.object(plugin_access, 'https', side_effect=AssertionError('unexpected network')))
        self.issuer = ECC.generate(curve='Ed25519')
        self.enterContext(patch.object(plugin_access, 'AUTHORITY', self.issuer.public_key().export_key(format='PEM')))

    def bind(self, root):
        access = plugin_access.Access(root)
        self.addCleanup(access.close)
        access._key = plugin_access._device(access.path/'device.bin', True)
        now = int(time.time())
        lease = dict(schema='moect-access/1', device=access.device, status='active', tier='moect-all-lifetime',
                     uid='a'*32, tail='ABCDEF', generation=1, issued=now, until=now+3600)
        access._accept(sign_feed(lease, self.issuer.export_key(format='PEM')), persist=True)
        return access.device

    def test_deleting_the_program_keeps_the_activated_profile_and_plugin_directory(self):
        device = self.bind(self.current)
        with tempfile.TemporaryDirectory(dir=self.home) as program:
            with patch.object(sys, 'executable', str(Path(program)/'Moect.exe')):
                old = Service(Path(program)/'ui')
                self.addCleanup(old.shutdown)
                self.assertTrue(old.plugins.access.active)
                self.assertEqual(old.root, self.current)
                old.save()
                old.shutdown()
        self.assertFalse(Path(program).exists())
        for kind in ('portable', 'installer'):
            folder = self.home/kind
            folder.mkdir()
            if kind == 'installer':
                (folder/'unins000.exe').touch()
            with patch.object(sys, 'executable', str(folder/'Moect.exe')):
                new = Service(folder/'ui')
                self.addCleanup(new.shutdown)
                self.assertTrue(new.plugins.access.active)
                self.assertEqual(new.plugins.access.device, device)
                self.assertEqual(new.plugins.root, self.current/'plugins')
                new.shutdown()

    def test_lost_legacy_settings_reuse_binding_but_custom_profiles_stay_isolated(self):
        device = self.bind(self.legacy)
        self.assertEqual(paths.app_data_root(), self.legacy)
        reopened = Service(self.home/'ui')
        self.addCleanup(reopened.shutdown)
        self.assertTrue(reopened.plugins.access.active)
        self.assertEqual(reopened.plugins.access.device, device)
        custom = Service(self.home/'ui', self.home/'separate')
        self.addCleanup(custom.shutdown)
        self.assertFalse(custom.plugins.access.snapshot()['bound'])
        self.assertFalse(self.current.exists())

    def test_existing_configuration_or_identity_takes_priority(self):
        self.bind(self.legacy)
        self.current.mkdir(parents=True)
        current_config = self.current/'config.json'
        current_config.write_text('{}', encoding='utf-8')
        self.assertEqual(paths.app_data_root(), self.current)
        current_config.unlink()
        self.bind(self.current)
        self.assertEqual(paths.app_data_root(), self.current)

    def test_incomplete_or_linked_credentials_do_not_select_an_old_profile(self):
        folder = self.legacy/'entitlements'
        folder.mkdir(parents=True)
        (folder/'device.bin').write_bytes(b'x')
        self.assertEqual(paths.app_data_root(), self.current)
        (folder/'pass.json').touch()
        self.assertEqual(paths.app_data_root(), self.current)
        (folder/'pass.json').write_bytes(b'x')
        with patch.object(paths, 'is_link', side_effect=lambda path: path == folder):
            self.assertEqual(paths.app_data_root(), self.current)

    def test_missing_or_relative_localappdata_never_falls_back_to_program_or_temp(self):
        for value in (None, '', 'MoectData'):
            with patch.dict(os.environ):
                if value is None:
                    os.environ.pop('LOCALAPPDATA', None)
                else:
                    os.environ['LOCALAPPDATA'] = value
                self.assertEqual(paths.app_data_root(), self.current)
