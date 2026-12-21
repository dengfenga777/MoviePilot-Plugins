import copy
import importlib.util
import sys
import types
import unittest
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class MediaType(Enum):
    MOVIE = '电影'
    TV = '电视剧'


def stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


class Base:
    def __init__(self):
        self.data = {}
        self.chain = Mock()
        self.systemconfig = Mock()

    def get_data(self, key):
        return copy.deepcopy(self.data.get(key))

    def save_data(self, key, value):
        self.data[key] = copy.deepcopy(value)


class Chain:
    def __init__(self, *args, **kwargs):
        self.messagehelper = None


class Download(Chain):
    calls = []
    fail = set()

    def download_single(self, **kwargs):
        title = kwargs['context'].torrent_info.title
        self.calls.append(title)
        return None if title in self.fail else 'hash'


class Meta:
    def __init__(self, title=None, subtitle=None):
        self.name = title


for name in ('app', 'app.chain', 'app.sdk', 'app.plugins', 'app.schemas'):
    stub(name)
stub('pytz')
stub('apscheduler'); stub('apscheduler.schedulers'); stub('apscheduler.triggers')
stub('apscheduler.schedulers.background', BackgroundScheduler=object)
stub('apscheduler.triggers.cron', CronTrigger=object)
stub('pydantic', BaseModel=object)
sys.modules['app'].schemas = SimpleNamespace(Response=list)
stub('app.chain.download', DownloadChain=Download)
stub('app.chain.subscribe', SubscribeChain=Chain)
stub('app.sdk.config', settings=SimpleNamespace(TZ='Asia/Shanghai'))
stub('app.sdk.logging', logger=Mock())
stub('app.sdk.media', Context=SimpleNamespace, MediaInfo=object, MetaInfo=Meta,
     TorrentInfo=SimpleNamespace, resolve_media_identity=lambda **kw: (None, None))
stub('app.sdk.network', RssHelper=object)
class MediaHelper:
    services = {}

    def get_services(self):
        return self.services


stub('app.sdk.services', RuleHelper=Mock, MediaServerHelper=MediaHelper)
stub('app.plugins', _PluginBase=Base)
stub('app.schemas', ExistMediaInfo=object)
stub('app.schemas.types', MediaSource=SimpleNamespace(TMDB='tmdb'), SystemConfigKey=SimpleNamespace(
    SubscribeFilterRuleGroups='rules'), MediaType=MediaType)

source = Path(__file__).resolve().parents[1] / 'plugins.v3' / 'rsssubscribemovienonotify' / '__init__.py'
spec = importlib.util.spec_from_file_location('rss_movie_plugin', source)
plugin_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin_module)
Plugin = plugin_module.RssSubscribeMovieNoNotify


def movie(media_id='1'):
    return SimpleNamespace(type=MediaType.MOVIE, media_source=SimpleNamespace(value='tmdb'), media_id=media_id,
                           title='Dear You', year=2026, title_year='Dear You (2026)', category='华语电影',
                           overview='', get_poster_image=lambda: '')


class MovieTests(unittest.TestCase):
    def test_production_and_site_filters(self):
        india = plugin_module._india_production
        self.assertTrue(india(SimpleNamespace(origin_country=["US", "IN"]), ""))
        self.assertTrue(india(SimpleNamespace(production_countries=[{"iso_3166_1": "IN"}]), ""))
        self.assertTrue(india(SimpleNamespace(), "印度"))
        self.assertFalse(india(SimpleNamespace(), "印度尼西亚"))
        self.assertFalse(india(SimpleNamespace(origin_country=["US"]), "India"))
        site = plugin_module._is_ubits
        self.assertTrue(site("UBits", []))
        self.assertTrue(site(None, ["https://www.ubits.example/rss"]))
        self.assertFalse(site("其他", ["https://example.org/ubits"]))

    def test_movie_year_window(self):
        for year in (2024, "2025", 2026):
            self.assertTrue(plugin_module._recent_movie(year, 2026))
        for year in (2023, None, "", 2027):
            self.assertFalse(plugin_module._recent_movie(year, 2026))

    def setUp(self):
        Download.calls = []
        Download.fail = set()
        self.plugin = Plugin()
        self.plugin._address = 'https://a.invalid/rss?passkey=secret\nhttps://b.invalid/rss'
        self.plugin._filter = False
        self.plugin._action = 'download'
        self.plugin.chain.media_exists.return_value = None
        self.plugin.chain.recognize_media.side_effect = lambda meta: movie('2' if 'Other' in meta.name else '1')
        self.feeds = {}
        self.plugin._RssSubscribeMovieNoNotify__fetch_rss = lambda url: self.feeds.get(url.split('/')[2], [])

    def feed(self, site, *items):
        self.feeds[site] = [{'title': title, 'guid': f'{site}:{title}', 'size': size} for title, size in items]

    def run_check(self):
        self.plugin._RssSubscribeMovieNoNotify__check()

    def test_batch_downloads_only_the_best_version(self):
        self.feed('a.invalid', ('Dear You 2026 1080p WEB-DL', 5), ('Dear You 2026 2160p WEB-DL', 10),
                  ('Dear You 2026 2160p WEB-DL HQ 60fps', 30))
        self.feed('b.invalid', ('Dear You 2026 2160p TX WEB-DL', 12))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p WEB-DL HQ 60fps'])
        self.run_check()
        self.assertEqual(len(Download.calls), 1)

    def test_same_resolution_prefers_rule_group_priority(self):
        # 电影规则组：4K & REMUX > 4K & HDR > 4K；同分辨率先看规则优先级，再看体积
        def pri(title):
            return 100 if 'REMUX' in title else 99 if 'HDR' in title else 98 if '2160p' in title else 92
        def filter_torrents(rule_groups=None, torrent_list=None, mediainfo=None):
            for torrent in torrent_list:
                torrent.pri_order = pri(torrent.title)
            return [t for t in torrent_list if '720p' not in t.title]
        self.plugin._filter = True
        self.plugin.chain.filter_torrents.side_effect = filter_torrents
        groups = SimpleNamespace(get_rule_group_by_media=lambda **kw: [SimpleNamespace(name='电影')])
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 40), ('Dear You 2026 2160p HDR WEB-DL', 20),
                  ('Dear You 2026 2160p UHD BluRay REMUX', 60), ('Dear You 2026 720p WEB-DL', 1))
        self.feed('b.invalid', ('Other 2026 1080p WEB-DL', 9), ('Other 2026 720p WEB-DL', 1))
        with patch.object(plugin_module, 'RuleHelper', lambda: groups):
            self.run_check()
        self.assertEqual(sorted(Download.calls), ['Dear You 2026 2160p UHD BluRay REMUX', 'Other 2026 1080p WEB-DL'])
        # 体积大但规则优先级低的不会被选中
        Download.calls = []; self.plugin.save_data('movie_downloads_v1', {}); self.plugin.save_data('history', [])
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 40), ('Dear You 2026 2160p HDR WEB-DL', 20))
        self.feed('b.invalid')
        with patch.object(plugin_module, 'RuleHelper', lambda: groups):
            self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p HDR WEB-DL'])

    def test_no_subtitle_download_gets_one_chinese_subtitle_version(self):
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 20))
        self.run_check()
        # 同分辨率出了中字版：补下一次
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 20), ('Dear You 2026 1080p [简繁中字]', 5),
                  ('Dear You 2026 2160p WEB-DL [简繁中字]', 18))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p WEB-DL', 'Dear You 2026 2160p WEB-DL [简繁中字]'])
        # 已有中字版，之后不再为中字下载
        self.feed('a.invalid', ('Dear You 2026 2160p REMUX [中字]', 60))
        self.run_check()
        self.assertEqual(len(Download.calls), 2)

    def test_chinese_subtitle_upgrade_after_resolution_upgrade(self):
        self.feed('a.invalid', ('Dear You 2026 1080p', 5))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p', 20))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p 中字', 20))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p 中字 HQ', 40))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 1080p', 'Dear You 2026 2160p', 'Dear You 2026 2160p 中字'])

    def test_legacy_record_without_subtitle_flag(self):
        self.plugin.save_data('movie_downloads_v1', {'tmdb:1': {'res': 2160, 'count': 1, 'title': 'Dear You 2026 2160p AMZN WEB-DL'}})
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 30), ('Dear You 2026 2160p 简繁英字幕', 20))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p 简繁英字幕'])

    def test_legacy_record_with_subtitles_or_chinese_movie_is_left_alone(self):
        self.plugin.save_data('movie_downloads_v1', {'tmdb:1': {'res': 2160, 'count': 1, 'title': 'Dear You 2026 2160p 中字'}})
        self.feed('a.invalid', ('Dear You 2026 2160p 简繁英字幕', 20))
        self.run_check()
        self.assertEqual(Download.calls, [])
        self.plugin.chain.recognize_media.side_effect = lambda meta: SimpleNamespace(**{**vars(movie()), 'original_language': 'zh'})
        self.plugin.save_data('movie_downloads_v1', {'tmdb:1': {'res': 2160, 'count': 1, 'title': 'Dear You 2026 2160p WEB-DL'}})
        self.run_check()
        self.assertEqual(Download.calls, [])

    def test_chinese_language_movie_does_not_wait_for_subtitles(self):
        self.plugin.chain.recognize_media.side_effect = lambda meta: SimpleNamespace(**{**vars(movie()), 'original_language': 'zh'})
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL', 20))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p WEB-DL 国语中字', 20))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p WEB-DL'])

    def test_each_movie_gets_one_download(self):
        self.feed('a.invalid', ('Dear You 2026 2160p', 10), ('Other 2026 2160p', 10), ('Other 2026 1080p', 5))
        self.run_check()
        self.assertEqual(sorted(Download.calls), ['Dear You 2026 2160p', 'Other 2026 2160p'])

    def test_equal_quality_prefers_earlier_feed(self):
        self.feed('a.invalid', ('Dear You 2026 2160p A', 10))
        self.feed('b.invalid', ('Dear You 2026 2160p B', 10))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p A'])

    def test_upgrades_once_to_higher_resolution(self):
        self.feed('a.invalid', ('Dear You 2026 1080p', 5))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 1080p', 5), ('Dear You 2026 1080p HQ', 9))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 1080p'])
        self.plugin.chain.media_exists.return_value = SimpleNamespace()
        self.feed('a.invalid', ('Dear You 2026 2160p', 10))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p HQ', 30))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 1080p', 'Dear You 2026 2160p'])

    def test_failed_download_tries_next_version(self):
        self.feed('a.invalid', ('Dear You 2026 2160p', 10), ('Dear You 2026 1080p', 5))
        Download.fail = {'Dear You 2026 2160p'}
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p', 'Dear You 2026 1080p'])
        self.assertEqual(self.plugin.data['movie_downloads_v1']['tmdb:1']['res'], 1080)

    def test_library_movie_is_not_downloaded(self):
        self.plugin.chain.media_exists.return_value = SimpleNamespace()
        self.feed('a.invalid', ('Dear You 2026 2160p', 10))
        self.run_check()
        self.assertEqual(Download.calls, [])

    def emby(self, *paths, fail=False):
        MediaHelper.services = {'EMBY': SimpleNamespace(type='emby', config=SimpleNamespace(
            config={'host': 'http://emby.invalid', 'apikey': 'k'}))}
        self.addCleanup(setattr, MediaHelper, 'services', {})
        items = [{'Id': '1', 'ProviderIds': {'Tmdb': '1'}, 'MediaSources': [{'Path': p} for p in paths]}]
        response = Mock()
        response.json.return_value = {'Items': items, 'TotalRecordCount': 1}
        if fail:
            response.raise_for_status.side_effect = RuntimeError('boom')
        patcher = patch('requests.get', return_value=response)
        self.addCleanup(patcher.stop)
        patcher.start()
        self.plugin.chain.media_exists.return_value = SimpleNamespace()

    def test_library_1080p_upgrades_once(self):
        self.emby('/strm/Dear You (2026) 1080p.WEB-DL.strm')
        self.feed('a.invalid', ('Dear You 2026 1080p HQ', 9), ('Dear You 2026 2160p', 10))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p HQ', 30))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 2160p'])

    def test_library_upgrade_counts_as_the_only_upgrade(self):
        self.emby('/strm/Dear You (2026) 720p.strm')
        self.feed('a.invalid', ('Dear You 2026 1080p', 9))
        self.run_check()
        self.feed('a.invalid', ('Dear You 2026 2160p', 30))
        self.run_check()
        self.assertEqual(Download.calls, ['Dear You 2026 1080p'])

    def test_library_unknown_or_4k_or_failure_does_not_upgrade(self):
        for paths, fail in ((['/strm/Dear You (2026).strm'], False),
                            (['/strm/Dear You 1080p.strm', '/strm/Dear You.strm'], False),
                            (['/strm/Dear You 2160p.strm'], False), (['/strm/Dear You 1080p.strm'], True)):
            self.setUp()
            self.emby(*paths, fail=fail)
            self.feed('a.invalid', ('Dear You 2026 2160p', 10))
            self.run_check()
            self.assertEqual(Download.calls, [], paths)

    def test_library_other_tmdb_is_ignored(self):
        self.emby('/strm/Dear You 1080p.strm')
        with patch('requests.get') as get:
            get.return_value.json.return_value = {'Items': [{'ProviderIds': {'Tmdb': '9'},
                                                           'MediaSources': [{'Path': 'x 720p'}]}]}
            self.feed('a.invalid', ('Dear You 2026 2160p', 10))
            self.run_check()
        self.assertEqual(Download.calls, [])

    def test_source_resolution(self):
        video = lambda w, h: {'MediaStreams': [{'Type': 'Video', 'Width': w, 'Height': h}], 'Path': 'x 720p'}
        self.assertEqual(plugin_module.source_resolution(video(3840, 1608)), 2160)
        self.assertEqual(plugin_module.source_resolution(video(1920, 800)), 1080)
        self.assertEqual(plugin_module.source_resolution({'Name': 'Zootopia 2.[WEBRIP SDR].1440p.H264'}), 1440)
        self.assertEqual(plugin_module.source_resolution({'Path': '/strm/X (2001).strm'}), 0)

    def test_resolution_and_mask(self):
        self.assertEqual(plugin_module.resolution('X 2026 2160p WEB-DL'), 2160)
        self.assertEqual(plugin_module.resolution('X 4K UHD'), 2160)
        self.assertEqual(plugin_module.resolution('X 2026 1080p'), 1080)
        self.assertEqual(plugin_module.resolution('X 2026 WEB-DL'), 0)
        self.assertEqual(plugin_module.mask_url('https://a/rss?passkey=abc&rows=10&rsskey=x'),
                         'https://a/rss?passkey=***&rows=10&rsskey=***')

    def test_extract_rss_metadata_and_silent_durable_notification(self):
        # 整页 HTML / 豆瓣简介不作为副标题，避免污染识别和中字判断
        sub, labels = plugin_module.extract_rss_metadata({
            'title': 'Belen 2025 2160p WEB-DL',
            'description': '<p><img src="https://x/a.jpg"/>◎译名 我们是伯利恒 中文字幕：无</p>',
            'labels': ['中字', '官种'],
        })
        self.assertIsNone(sub)
        self.assertEqual(labels, ['中字', '官种'])

        # 短副标题保留，标签参与中字判定
        self.feeds['a.invalid'] = [{
            'title': 'Dear You 2026 2160p WEB-DL',
            'guid': 'a:1',
            'size': 20,
            'description': '<p><img src="https://x/a.jpg"/>◎译名 亲爱的你 中文简介</p>',
            'labels': [],
        }]
        self.run_check()
        self.assertFalse(self.plugin.data['movie_downloads_v1']['tmdb:1']['cnsub'])

        self.feeds['a.invalid'] = [{
            'title': 'Dear You 2026 2160p WEB-DL V2',
            'guid': 'a:2',
            'size': 20,
            'subtitle': '简繁字幕',
            'labels': ['中字'],
        }]
        self.run_check()
        self.assertTrue(self.plugin.data['movie_downloads_v1']['tmdb:1']['cnsub'])
        self.assertEqual(len(Download.calls), 2)

        # MoviePilot v3.3 持久通知队列应被静默
        chain = plugin_module.SilentDownloadChain()
        self.assertIsNone(chain._build_download_notification(media=None))


if __name__ == '__main__':
    unittest.main()
