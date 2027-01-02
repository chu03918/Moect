"""Synthetic, authenticated model updates. No connection or existing profile is used."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from Cryptodome.PublicKey import ECC
from Cryptodome.Signature import eddsa

from core import plugin_access as auth, plus_catalog as catalog, plugins
from core.model_update import ModelArchive
from core.online_protocol import signed_payload


ID = 'plus-bge'
MODEL = 'bge.int8.onnx'
RUNTIME = 'runtime/win-x64/onnxruntime.dll'
OTHER = 'runtime/linux-x64/libonnxruntime.so'


def sign(key, value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return dict(payload=auth._b64(raw), signature=auth._b64(eddsa.new(key, 'rfc8032').sign(raw)))


def archive(files):
    out = BytesIO()
    with zipfile.ZipFile(out, 'w') as package:
        for path, blob in files.items():
            compression = zipfile.ZIP_DEFLATED if path.endswith('.json') else zipfile.ZIP_STORED
            package.writestr(path, blob, compression)
    return out.getvalue()


def fixture(publisher, version):
    old = version == '1.0.0'
    data = dict(id=ID, type='bge', version=version)
    files = {
        'plugin.json': json.dumps(dict(data, schema='moect-plus/1')).encode(),
        'content.json': b'{}', 'LICENSE': b'test fixture',
        MODEL: bytes(range(256)) * 8200,
        'tokenizer.json': json.dumps(dict(version=version)).encode(),
        'rerank.int8.onnx': b'r' * 75000,
        RUNTIME: b'w' * 75000,
        OTHER: (b'x' if old else b'y') * 76000,
        'licenses/model.txt': version.encode(),
    }
    blob = archive(files)
    details = {k:[len(v), sha256(v).hexdigest()] for k, v in files.items()}
    receipt = sign(publisher, dict(data, schema='moect-extension/1' if old else catalog.MODEL_SCHEMA,
                                    files=details, size=len(blob), sha256=sha256(blob).hexdigest(),
                                    name='合成模型', description='离线测试'))
    return catalog.receipt(receipt), files, blob


class Response(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = {'Content-Length':str(len(data)), **headers}

    def getheader(self, key, default=None):
        return self.headers.get(key, default)


class Origin:
    """Handle the real HTTP client's headers and signed body on a fake connection."""
    def __init__(self, blob, digest, device):
        self.blob = blob
        self.digest = digest
        self.public = device.public_key().export_key(format='PEM')
        self.calls = []
        self.nonces = set()
        self.respond = lambda *args: None

    def connection(self, host, timeout):
        assert host == auth.HOST and timeout > 0
        def request(method, path, body, headers):
            assert method == 'POST' and path == auth.PREFIX+'download'
            assert headers['X-Moect-Runtime'] == '2' and headers['Accept-Encoding'] == 'identity'
            packet = json.loads(body)
            if 'offer' in packet:
                assert packet == dict(id=ID, offer='limited', sha256=self.digest)
                detail = packet
            else:
                detail = signed_payload(packet, self.public)
                assert detail['action'] == 'download' and detail['id'] == ID
                assert detail['sha256'] == self.digest and detail['generation'] == 1
                assert detail['nonce'] not in self.nonces
                self.nonces.add(detail['nonce'])
            count = len(self.blob)
            value = headers.get('Range')
            if value:
                first, last = value.removeprefix('bytes=').split('-')
                start, end = int(first), int(last) + 1 if last else count
                assert 0 <= start < end <= count
                standard = Response(self.blob[start:end], 206,
                                    **{'Content-Range':f'bytes {start}-{end-1}/{count}'})
                self.calls.append((start, end))
            else:
                standard = Response(self.blob)
                self.calls.append(None)
            connection.response = self.respond(detail, standard) or standard

        connection = SimpleNamespace(request=request, connect=lambda:None, close=lambda:None,
                                     getresponse=lambda:connection.response)
        return connection


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(plugins, 'runtime_tag', return_value='win-x64'))
        issuer = self.issuer = ECC.generate(curve='Ed25519')
        publisher = ECC.generate(curve='Ed25519')
        for attr, key in (('AUTHORITY',issuer), ('PUBLISHER',publisher)):
            self.enterContext(patch.object(auth, attr, key.public_key().export_key(format='PEM')))
        self.old, self.before, _ = fixture(publisher, '1.0.0')
        self.new, self.after, blob = fixture(publisher, '1.1.0')
        device = ECC.generate(curve='Ed25519')
        self.origin = Origin(blob, self.new['sha256'], device)
        self.enterContext(patch.object(auth, 'https', self.origin.connection))
        self.service = SimpleNamespace(root=self.home, lock=threading.RLock(), _closed=False,
                                       config={'tasks':[]}, online=SimpleNamespace(config={}))
        self.manager = plugins.Plugins(self.service)
        self.access = self.manager.access
        self.addCleanup(self.access.close)
        self.access._key = device
        now = int(time.time())
        self.lease = dict(schema='moect-access/1', status='active', tier='moect-all-lifetime',
                          issued=now, until=now+3600, generation=1, tail='ABCDEF',
                          device=self.access.device, uid='a'*32)
        self.access._accept(sign(issuer, self.lease), persist=False)
        self.current = self.manager.root/ID
        for name in plugins.platform_files(self.old):
            path = self.current/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(self.before[name])
        (self.current/plugins.RECEIPT).write_bytes(self.old['receipt'])
        self.manager.active[ID] = self.old
        self.manager.plus_catalog[ID] = self.new
        self.state = self.manager.states[ID] = dict(id=ID, installed=True, enabled=True,
                                                   phase='idle', **plugins.details(self.old))
        self.manager._reconcile(ID)
        self.enterContext(patch.object(self.manager, '_refresh_plus', return_value=True))
        self.cancel = threading.Event()

    def install(self):
        self.manager.operation = (ID, self.cancel)
        self.manager._run(ID, self.cancel, None, False, self.new)
        self.assertIsNone(self.manager.operation)
        self.assertEqual(list(self.manager.root.glob('.install-*')), [])
        self.assertFalse((self.manager.root/('.rollback-'+ID)).exists())

    def verify(self, installed):
        spec = self.new if installed else self.old
        self.assertEqual(self.state['version'], spec['version'], self.state.get('error'))
        self.assertEqual(self.manager.active[ID], spec)
        plugins.verify_files(self.current, spec)
        self.assertEqual((self.current/plugins.RECEIPT).read_bytes(), spec['receipt'])
        self.assertFalse((self.current/OTHER).exists())

    def interval(self, name):
        with zipfile.ZipFile(BytesIO(self.origin.blob)) as package:
            entry = package.getinfo(name)
            stop = min((i.header_offset for i in package.infolist() if i.header_offset > entry.header_offset),
                       default=package.start_dir)
            return entry.header_offset, stop

    def test_only_changed_members_current_platform_and_fresh_nonce(self):
        self.manager._disabled(ID).touch()
        self.state['enabled'] = False
        self.install()
        self.verify(True)
        self.assertFalse(self.state['enabled'])
        self.assertFalse(self.state['updateVersion'])
        size = self.new['size']
        self.assertEqual(self.interval('plugin.json')[0], 0)
        self.assertCountEqual(self.origin.calls, [
            (size - ModelArchive.TAIL, size), self.interval('plugin.json'), self.interval('tokenizer.json')])
        self.assertEqual(len(self.origin.nonces), len(self.origin.calls))
        self.assertLess(sum(b-a for a,b in self.origin.calls), size // 50)

    def test_repair_changed_local_bytes_and_missing_file(self):
        (self.current/RUNTIME).unlink()
        (self.current/'rerank.int8.onnx').write_bytes(b'!' * len(self.before['rerank.int8.onnx']))
        self.install()
        self.verify(True)
        self.assertIn(self.interval('rerank.int8.onnx'), self.origin.calls)
        self.assertIn(self.interval(RUNTIME), self.origin.calls)
        self.assertNotIn(self.interval(MODEL), self.origin.calls)

    def test_unsupported_range_falls_back_to_verified_zip(self):
        self.origin.respond = lambda packet, res: Response(self.origin.blob)
        self.install()
        self.verify(True)
        self.assertEqual(len(self.origin.calls), 2)
        self.assertIsNone(self.origin.calls[-1])

    def test_untrusted_range_responses_never_fall_back(self):
        for kind in ('content-range','length','short','error','expired','rate','invalid-json'):
            def error(packet, response):
                if kind == 'content-range':
                    response.headers['Content-Range'] = 'bytes 0-1/2'
                elif kind == 'length':
                    response.headers['Content-Length'] = '12'
                elif kind == 'short':
                    response.truncate(2)
                elif kind == 'invalid-json':
                    return Response(b'invalid', **{'Content-Type':'application/json'})
                else:
                    response.status = {'error':416,'expired':409,'rate':429}[kind]
                return response
            with self.subTest(kind=kind):
                self.origin.calls.clear()
                self.origin.respond = error
                self.install()
                self.assertEqual(self.state['phase'], 'error')
                self.assertNotIn(None, self.origin.calls)
                self.verify(False)

    def test_bad_member_crc_wrong_digest_and_unexpected_paths(self):
        original = self.origin.blob
        for kind in ('crc','digest','unknown'):
            with self.subTest(kind=kind):
                self.origin.calls.clear()
                self.origin.blob = original
                if kind == 'crc':
                    # Alter the central CRC for the first member, not deflate padding.
                    with zipfile.ZipFile(BytesIO(original)) as package:
                        offset = package.start_dir + 16
                    self.origin.blob = original[:offset] + bytes([original[offset]^255]) + original[offset+1:]
                else:
                    files = self.after.copy()
                    if kind == 'digest':
                        files['licenses/model.txt'] = b'9.9.9'
                    else:
                        files['licenses/extra.txt'] = files.pop('licenses/model.txt')
                    self.origin.blob = archive(files)
                self.install()
                self.assertEqual(self.state['phase'], 'error')
                self.assertNotIn(None, self.origin.calls)
                self.verify(False)

    def test_cancel_during_local_copy_preserves_old_tree(self):
        copy = plugins._copy_verified
        def cancel(src, out, size, digest, advance):
            def progress(count):
                if size == len(self.before[MODEL]):
                    self.cancel.set()
                advance(count)
            return copy(src, out, size, digest, progress)
        with patch.object(plugins, '_copy_verified', cancel):
            self.install()
        self.assertTrue(self.cancel.is_set())
        self.assertEqual(self.state['phase'], 'idle')
        self.verify(False)
        self.assertNotIn(self.interval('tokenizer.json'), self.origin.calls)

    def test_cancel_while_receiving_tiny_network_blocks(self):
        reads = []
        def cancel_after_first(packet, res):
            def slow(n):
                reads.append(n)
                self.cancel.set()
                return res.read(min(3, n))
            res.read1 = slow
        self.origin.respond = cancel_after_first
        self.install()
        self.assertEqual(len(reads), 1)
        self.assertEqual(self.state['phase'], 'idle')
        self.verify(False)

    def test_no_space_for_full_fallback_keeps_existing_model(self):
        self.origin.respond = lambda packet, res: Response(self.origin.blob)
        # Enough to assemble only the staged tree, not a second copy of the ZIP.
        free = plugins.details(self.new)['installedSize'] + 8 * plugins.BLOCK + 32
        with patch.object(plugins.shutil, 'disk_usage', return_value=SimpleNamespace(free=free)):
            self.install()
        self.assertEqual(self.state['error'], plugins.NO_SPACE)
        self.assertNotIn(None, self.origin.calls)
        self.verify(False)

    def test_invalid_fallback_package_never_replaces_existing_tree(self):
        self.origin.respond = lambda packet, res: Response(self.origin.blob[:-1] + b'X')
        self.install()
        self.assertEqual(self.state['phase'], 'error')
        self.assertIsNone(self.origin.calls[-1])
        self.verify(False)

    def test_failed_final_rename_restores_disabled_model(self):
        self.manager._disabled(ID).touch()
        self.state['enabled'] = False
        rename = Path.rename
        def busy(path, dest):
            if path.name == 'ready' and dest == self.current:
                raise PermissionError('synthetic model in use')
            return rename(path, dest)
        with patch.object(Path, 'rename', busy):
            self.install()
        self.assertEqual(self.state['phase'], 'error')
        self.assertTrue(self.manager._disabled(ID).is_file())
        self.verify(False)

    def test_full_member_validation_when_importing_all_platforms(self):
        path = self.home/'model.zip'
        files = self.after.copy()
        files[OTHER] = b'?' * len(files[OTHER])
        path.write_bytes(archive(files))
        staged = self.home/'staged'
        staged.mkdir()
        with self.assertRaisesRegex(ValueError, plugins.INVALID):
            plugins.verify_files(path, self.new, target=staged, all_platforms=True)

    def test_unauthorized_rejected_before_transport(self):
        self.access.lease = {}
        with self.assertRaisesRegex(ValueError, auth.LOCKED):
            ModelArchive(self.access, self.new)
        self.assertEqual(self.origin.calls, [])

    def test_revocation_is_authoritative_and_preserves_old_files(self):
        def revoked(packet, response):
            data = dict(self.lease, status='revoked', nonce=packet['nonce'])
            return Response(json.dumps(sign(self.issuer, data)).encode(),
                            **{'Content-Type':'application/json'})
        self.origin.respond = revoked
        notifications = []
        self.access.on_change = lambda: notifications.append((self.access.active, self.access._operation.locked()))
        self.install()
        self.verify(False)
        self.assertEqual(notifications, [(False, False)])
        self.assertFalse(self.access.active)
        self.assertEqual(self.state['error'], auth.LOCKED)
        self.assertEqual(len(self.origin.calls), 1)

    def test_limited_offer_and_expiry_within_stream(self):
        now = time.time()
        self.access.lease = {}
        self.access._server_clock = now, now, time.monotonic()
        self.access.offer = auth.Offer(int(now)-100, int(now)+600, frozenset([ID]))
        with self.access.download_response(self.new, 0, 12) as res:
            self.assertEqual(res.read(), self.origin.blob[:13])
        def expire(packet, response):
            if len(self.origin.calls) == 3:
                self.access.offer = auth.Offer()
        self.origin.respond = expire
        self.install()
        self.verify(False)
        self.assertEqual(self.state['error'], auth.LOCKED)
        self.assertEqual(len(self.origin.nonces), 0)

    def test_catalog_change_during_transfer_prevents_commit(self):
        def replace(packet, response):
            self.manager.plus_catalog[ID] = self.old
        self.origin.respond = replace
        self.install()
        self.assertEqual(self.state['error'], plugins.CHANGED)
        self.verify(False)

    def test_invalid_receipt_must_not_commit_even_if_bytes_are_valid(self):
        self.new['receipt'] = b'{}'
        self.install()
        self.assertEqual(self.state['phase'], 'error')
        self.verify(False)
