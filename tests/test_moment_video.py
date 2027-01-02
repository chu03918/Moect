"""Local Moments videos: no network, real playback samples, isolated fake account."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from core.account_exporting import MomentResources, export_moments
from core.account_assets import MomentsCatalog
from core.data import Archive
from core.media_codec import MediaCodec
from core.moment_video import LocalVideos, mp4_info
from tests.test_account_assets import asset_fixture
from tests.test_resources import ASSETS, MP4
from tests.test_core import USER


def checksum(blob):
    return hashlib.md5(blob, usedforsecurity=False).hexdigest()


class SnsVideos(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library,_=asset_fixture(self.root)
        self.enterContext(patch('core.media_codec.app_data_root', return_value=self.root/'private'))
        self.enterContext(patch('core.resources.ResourceStore._download',side_effect=AssertionError('offline')))
        self.archive=Archive(self.library)
        self.addCleanup(self.archive.close)
        self.cache=Path(self.library['account_dir'])/'cache/2027-01/Sns/Video'
        self.folder=self.root/'out'
        self.folder.mkdir()
        self.expected=checksum(MP4)

    def records(self, count=1, size=None):
        path=Path(self.library['root'])/'sns/sns.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DELETE FROM SnsTimeLine')
            for i in range(count):
                xml=f"""<TimelineObject><id>{500+i}</id><username>{USER}</username><createTime>{1000+i}</createTime>
                <ContentObject><type>15</type><mediaList><media><id>{900+i}</id><type>6</type>
                <url md5="{self.expected.upper()}">https://example.invalid/media</url>
                <size totalSize="{len(MP4) if size is None else size}"/><videoDuration>1.00</videoDuration>
                </media></mediaList></ContentObject></TimelineObject>"""
                db.execute('INSERT INTO SnsTimeLine VALUES (?,?,?,NULL)',(500+i,USER,xml))

    def file(self, blob, suffix='.tmp', direct=False):
        name=checksum(b'500_900_3') if direct else 'e'*32
        path=self.cache/name[:2]/(name[2:]+suffix)
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_bytes(blob)
        return path

    def export(self, videos=True):
        export_moments(self.archive,self.library,dict(includeVideos=videos,includeImages=False),
                       self.folder,ASSETS,lambda *a:None,lambda:None,lambda _:None)
        raw=(self.folder/'data.json').read_text(encoding='utf8')
        self.assertNotIn(self.expected,raw.lower())
        return json.loads(raw)['items']

    def test_full_tmp_over_smaller_mp4_for_duplicate_posts(self):
        large=MP4+b'\x00\x00\x00\x0cfreeabcd'
        self.expected=checksum(large)
        self.records(count=3)
        original=self.file(large)
        self.file(MP4,'.mp4')
        posts=self.export()
        self.assertEqual(len(posts),3)
        for i,post in enumerate(posts,1):
            resource=post['resources'][0]
            self.assertEqual(resource['path'],f'resources/video/{i}.mp4')
            self.assertEqual((self.folder/resource['path']).read_bytes(),large)
        self.assertEqual(original.read_bytes(),large)

    def test_same_size_and_duration_are_never_an_identity(self):
        self.records()
        self.file(MP4[:-1]+bytes([MP4[-1]^1]))
        self.assertEqual(self.export()[0]['media_status'],['missing'])

    def test_incomplete_direct_match_is_not_published(self):
        self.records()
        path=self.file(MP4[:-23],'.mp4',True)
        self.assertIsNone(mp4_info(path))
        post=self.export()[0]
        self.assertEqual(post['resources'],[])
        self.assertEqual(post['media_diagnostics'][0]['reason'],'video_incomplete')

    def test_old_preview_key_and_truncated_preview_fallback(self):
        self.records()
        item=next(MomentsCatalog(self.library,USER).posts())['media'][0]
        old=dict(item)
        old.pop('_video')
        key=MomentResources.media_key(old)
        self.assertEqual(MomentResources.media_key(item),key)
        preview=Path(self.library['root'])/'preview'
        preview.mkdir(exist_ok=True)
        (preview/'truncated.mp4').write_bytes(MP4[:-37])
        (preview/'media.json').write_text(json.dumps({key:dict(status='available',
            resources=[dict(kind='video',path='truncated.mp4')])}))
        path=self.file(MP4,'.mp4',True)
        with patch.object(LocalVideos,'matches',return_value=[]):
            post=self.export()[0]
        self.assertEqual((self.folder/post['resources'][0]['path']).read_bytes(),path.read_bytes())

    def test_file_changed_during_conversion_is_not_published(self):
        self.records()
        self.file(MP4)
        def replace(source, destination):
            source.write_bytes(MP4[:-90])
            return source
        with patch.object(MediaCodec,'video',side_effect=replace):
            post=self.export()[0]
        self.assertEqual(post['resources'],[])
        self.assertEqual(post['media_diagnostics'][0]['reason'],'video_incomplete')

    def test_skipped_video_does_not_open_the_index(self):
        self.records()
        with patch.object(MomentResources,'_local_index',side_effect=AssertionError('unexpected scan')):
            self.assertEqual(self.export(False)[0]['media_status'],['skipped'])

    def test_wait_for_complete_and_reject_links(self):
        self.records()
        self.file(MP4[:len(MP4)//2])
        other=self.root/'outside.mp4'
        other.write_bytes(MP4)
        try:
            (self.cache/'linked.mp4').symlink_to(other)
        except OSError:
            pass
        self.assertEqual(self.export()[0]['resources'],[])

    def test_odd_dimensions_are_padded_on_conversion(self):
        import imageio_ffmpeg
        src=self.root/'odd.mp4'
        dst=self.root/'even.mp4'
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-loglevel','error','-f','lavfi',
            '-i','testsrc=size=161x121:rate=2','-frames:v','2','-c:v','libx264','-pix_fmt','yuv444p',str(src)],
            check=True,timeout=15)
        self.assertEqual(MediaCodec(lambda:None).video(src,dst),dst)
        self.assertGreater(mp4_info(dst),0)


if __name__=='__main__':
    unittest.main()
