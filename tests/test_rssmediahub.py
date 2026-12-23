"""Exercise the merged cleanup with an in-memory downloader only."""
import importlib
import sys
import types
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace as NS

from test_qb_low_space_cleanup import _stub_moviepilot, _Downloader, _t, GB

pkg = types.ModuleType('hubtest')
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / 'plugins.v3/rssmediahub')]
sys.modules['hubtest'] = pkg
hr = importlib.import_module('hubtest.hr')


class PackGuardTests(unittest.TestCase):
    def setUp(self):
        self.engine = importlib.import_module("hubtest.engine")

    def test_thresholds(self):
        guard = self.engine.pack_guard
        size = 300 * 1024**3
        self.assertFalse(guard(size-1, 300, 99))
        self.assertTrue(guard(size, 2, 1))
        self.assertTrue(guard(str(size), 848, 543))
        self.assertTrue(guard(None, 100, 100))
        self.assertFalse(guard(size*2, 1, 1))

    def test_strict_uses_actual_pack_size_and_selected_count(self):
        guard = self.engine.torrent_guard
        pack = NS(files=[NS(name=f"Show.S01E{i:03d}.mkv") for i in range(1, 121)], total_size=2**30)
        self.assertFalse(guard(pack, range(120), set(range(99))))
        self.assertTrue(guard(pack, range(120), set(range(100))))
        pack.total_size = 300 * 2**30
        self.assertTrue(guard(pack, [1], {1}))
        single = NS(files=[NS(name="E01.mkv"),NS(name="E01.srt")],total_size=pack.total_size)
        self.assertFalse(guard(single,[1],{1}))

    def test_whole_pack_fallback(self):
        guard = self.engine.torrent_guard
        pack = NS(files=[NS(name="clip.mkv")]*100, total_size=2**30)
        self.assertTrue(guard(pack))
        pack.files = [NS(name="part.mkv"),NS(name="E01-E99.mkv")]
        self.assertTrue(guard(pack))
        pack.files = [NS(name="E001-E848.mkv")]
        self.assertTrue(guard(pack))
        pack.files = [NS(name="clip.mp4")]*2
        self.assertFalse(guard(pack))
        pack.total_size = 300*2**30
        self.assertTrue(guard(pack))


class EpisodeTitleTests(unittest.TestCase):
    def test_staged_season_and_media_identity(self):
        engine = importlib.import_module("hubtest.engine")
        with TemporaryDirectory() as root:
            for category in ("am/日漫", "zy", "tv/欧美", "movie"):
                folder = Path(root) / category / "蓝色音乐节 (2022) {tmdb-209504}/Season 04"
                folder.mkdir(parents=True)
                for name in ("蓝色音乐节 S04E01 2160p.mkv", "Show S03E02.mkv", "Show S04E03.srt",
                             "Show S04E04.mkv.part", "Show S04E05 花絮.mkv"):
                    (folder / name).write_bytes(b"x")
                (folder / "Show S04E06.mp4").touch()
            staged = engine.Library.staging_index(root)
            self.assertEqual(set(staged), {"209504"})
            self.assertEqual(staged["209504"].coverage(), {"4": [1]})
            self.assertEqual(len(staged["209504"].episodes[4, 1]), 3)
            lib = engine.Library({(4, 1): [{"Path": "Show S04E01 1080p.mkv"}]})
            view = lib.with_staging(staged["209504"])
            self.assertEqual(len(lib.episodes[4, 1]), 1)
            plan = engine.decide([1, 2], 4, view, (2160, 1, 2),
                                 lambda item: engine.quality(item["Path"], item),
                                 mode="chase", target=engine.TARGETS["2160p"])
            self.assertEqual(plan.selected, {2})
            self.assertEqual(engine.Library.staging_index(""), {})

    def test_explicit_number_in_numeric_show(self):
        clean = importlib.import_module("hubtest.engine").episode_title
        title = "[电视剧]12 12 12 S01 2026 1080p ATVP WEB-DL H.264 DDP5.1.Atmos-HHWEB[12 12 12 | 第08集 | 1080p SDR]"
        self.assertEqual(clean(title), title.replace("S01 ", "S01E08 "))
        self.assertEqual(clean(clean(title)), clean(title))
        for text in ("Show S01E09 [第08集]", "Show S01 E01-E08 [第08集]", "Show S01 [第01-08集]",
                     "Show S01 S02 [第08集]", "Show S01 [全12集 | 第08集]", "Show S01 [第08集 | 第09集]",
                     "Show S01 [第0集]", "Show S01 [剧情：回顾第08集]"):
            self.assertEqual(clean(text), text)

    def test_verified_episode_rechecks_library(self):
        engine = importlib.import_module("hubtest.engine")
        torrent = NS(files=[NS(name="12.12.12.S01.2026.1080p/12.12.12.S01E08.2026.1080p-HHWEB.mkv"),
                            NS(name="12.12.12.S01E08.zh.srt")])
        actual = engine.verified_episodes(torrent, 1, [12], {12})
        self.assertEqual(actual, [8])
        library = engine.Library({(1, 8): [{"Path": "12 12 12 S01E08 2160p.mkv"}]})
        def plan(lib):
            return engine.decide(actual, 1, lib, (1080, 0, 0),
                                 lambda item: engine.quality(item["Path"], item), mode="missing").selected
        self.assertEqual(plan(library), set())
        self.assertEqual(plan(engine.Library()), {8})
        self.assertEqual(plan(engine.Library().with_staging(library)), set())

    def test_untrusted_conflict_never_expands(self):
        engine = importlib.import_module("hubtest.engine")
        for names in (["S02E08.mkv"], ["S01E08-E09.mkv"], ["S01E08.mkv", "S01E09.mkv"],
                      ["S01E08.sample.mkv"], ["E08.mkv"], ["S01E08.srt"], ["S01E00.mkv"]):
            with self.subTest(names=names), self.assertRaises(engine.UnsafeSelection):
                engine.verified_episodes(NS(files=[NS(name=n) for n in names]), 1, [12], {12})
        pack = NS(files=[NS(name="S01E08.mkv"), NS(name="S01E09.mkv")])
        self.assertEqual(engine.verified_episodes(pack, 1, [8, 9], {9}), [8, 9])
        with self.assertRaises(engine.UnsafeSelection):
            engine.verified_episodes(pack, 1, [8, 9, 10], {9, 10})

    def test_alternate_number(self):
        clean = importlib.import_module('hubtest.engine').episode_title
        title = "Show S10E19 2160p-FROGWeb[凡人修仙传 第10季 对应单季E177- | 第10季 第19集]"
        self.assertEqual(clean(title), title.replace("对应单季E177- ", " "))
        self.assertEqual(clean("Show S10E18-E19 [对应单季：E176-E177]"), "Show S10E18-E19 [ ]")
        for original in ["Show S10E19-E177", "Show S10 全24集", "Show [对应单季E177]", "Show S10E19"]:
            self.assertEqual(clean(original), original)


class HRTests(unittest.TestCase):
    def test_chd_details(self):
        chd = importlib.import_module('hubtest.chd')
        sample = ('<a href="userdetails.php?id=42">H&amp;R: 0</a>'
                  '<img class="sticky1">免费<a href="download.php?id=92&amp;extra=1">下载</a>'
                  '<table><tr><td class="rowhead">基本信息</td><td>大小：1 GB 类型: Movies {}'
                  '</td></tr><tr><td class="rowhead">种子文件</td></tr></table>')
        self.assertEqual(chd.parse(sample.format(""), "92"), "none")
        self.assertIsNone(chd.parse(sample.format(""), "93"))
        self.assertIsNone(chd.parse(sample.replace("userdetails", "login").format(""), "92"))
        self.assertIsNone(chd.parse(sample.replace("种子文件", "").format(""), "92"))
        self.assertIsNone(chd.parse(sample.format("H&amp;R: 7day"), "92"))
        self.assertEqual(hr.evidence(1, structured=True), "hr")
        for n in (1, 2, 3, 5):
            level = f"H{n}"
            for label in (level, f"<b>H&amp;R:&nbsp;</b>{n}day"):
                self.assertEqual(chd.parse(sample.format(label), "92"), level)
                self.assertEqual(hr.hours(label), n*24)
            record = chd.completed(chd.enqueue("unknown", "unknown", "92"), level, 0)
            self.assertFalse(self.run_cleanup(n*24-1, records={"a":record}))
            self.assertTrue(self.run_cleanup(n*24, records={"a":record}))

    def test_chd_retry_and_cache(self):
        chd = importlib.import_module('hubtest.chd')
        url = "https://ptchdbits.co/details.php?id=42"
        self.assertEqual(chd.torrent_id(url), "42")
        self.assertIsNone(chd.torrent_id(url.replace(".co", ".co.invalid")))
        self.assertIsNone(chd.torrent_id(url, url+"1"))
        entry = chd.enqueue(None, "unknown", "42")
        failed = chd.completed(entry, None, 100)
        self.assertEqual(hr.stored(failed), "retry")
        self.assertGreater(failed["next"], 100)
        self.assertFalse(self.run_cleanup(90, title="A-HHWEB", records={"a":failed}))
        clean = chd.completed(failed, "none", 300)
        self.assertTrue(self.run_cleanup(1, title="A-CHDWEB", records={"a":clean}))
        self.assertEqual(chd.enqueue(clean, "unknown", "42"), clean)
        self.assertEqual(hr.stored(chd.enqueue(clean, "H5", "42")), "H5")

    def test_markers(self):
        for marker, expected in [('H3',72), ('[H5]',120), ('H&amp;R:&nbsp;</b>5day',120),
                                 ('H&R: 3 days',72), ('H3 H5',120), ('H&R',120),
                                 ('三级置顶',120), ('CHDWEB',0), ('H265',0)]:
            with self.subTest(marker=marker):
                self.assertEqual(hr.hours(marker), expected)

    def test_scope(self):
        self.assertEqual(hr.rss_hours({'labels':['H3']}, '彩虹岛', ''),72)
        self.assertEqual(hr.rss_hours({'hr':5}, '', 'https://ptchdbits.co/rss'),120)
        self.assertEqual(hr.rss_hours({}, 'CHDBits', ''),120)
        self.assertEqual(hr.rss_hours({'title':'CHDWEB H5'}, 'other', 'https://example.org'),0)
        self.assertFalse(hr.chd_url('https://example.org/ptchdbits.co'))

    def run_cleanup(self, hours, tags='', tracker='https://tracker.chdbits.xyz/announce',
                    records=None, companion=False, failed=False, title="a"):
        task = _t('a', 300, 0, path='/downloads/season', tags=tags)
        task.update(name=title, seeding_time=hours*3600, completion_on=1, tracker=tracker)
        entries = [task]
        if companion:
            entries.append(_t('b', 200, 30, path='/downloads/season/e01.mkv'))
        downloader = _Downloader(entries)
        downloader.get_trackers = lambda key: None if failed else [tracker]
        services = {'qb': NS(instance=downloader)}
        with patch.dict(sys.modules):
            _stub_moviepilot(services)
            module = importlib.import_module('hubtest.cleanup')
            owner = Mock()
            owner.get_data.side_effect=lambda k: records if k=='chd_hr_v1' else []
            part = module.QbLowSpaceCleanup(owner,'cleanup')
            part.init_plugin(dict(enabled=True, cron='*/30 * * * *', downloaders=['qb'],
                                  check_path='/', dry_run=False))
            with patch.object(module.shutil,'disk_usage',return_value=NS(free=900*GB)):
                part.cleanup()
            return downloader.deleted

    def test_h3_and_h5(self):
        for level,bound in [('H3',72), ('H5',120),('',120)]:
            self.assertFalse(self.run_cleanup(bound-1,level))
            self.assertTrue(self.run_cleanup(bound,level))

    def test_actual_seed_only(self):
        self.assertFalse(self.run_cleanup(0,'H3'))
        self.assertFalse(self.run_cleanup(73,'H3',records={'a':120}))
        self.assertTrue(self.run_cleanup(73,records={'a':72}))

    def test_cross_seed(self):
        self.assertFalse(self.run_cleanup(80,'H5',companion=True))
        self.assertTrue(self.run_cleanup(120,'H5',companion=True))

    def test_no_hr_is_explicit(self):
        for value in (False, 0, '0', 'false', 'no', '无'):
            self.assertEqual(hr.rss_state({'hr': value}, '彩虹岛', ''), 'none')
        for result in ({}, {'hr': None}, {'hr': ''}, {'labels': ['Free', '2xFree']},
                       {'description': 'H&amp;R: 0'}, {'title': 'CHDWEB'}):
            self.assertEqual(hr.rss_state(result,'CHDBits',''), 'unknown')
        for flag in ('无HR', 'CHD-NOHR', 'No H&R', 'H&R: 无'):
            self.assertEqual(hr.rss_state({'labels':[flag]},'CHDBits',''), 'none')
            self.assertTrue(self.run_cleanup(1, flag))
        self.assertTrue(self.run_cleanup(1, records={'a':'none'}))
        self.assertFalse(self.run_cleanup(1, 'Free'))
        self.assertFalse(self.run_cleanup(1, 'MOVIEPILOT,CHD-NOHR'))

    def test_conflicts_keep_protection(self):
        self.assertEqual(hr.rss_state({'hr':False,'tags':['免费','H5']},'彩虹岛',''),'H5')
        self.assertEqual(hr.rss_state({'hit_and_run':True,'hr':3},'彩虹岛',''),'H3')
        self.assertEqual(hr.rss_state({'hr':'3day'},'彩虹岛',''),'H3')
        self.assertFalse(self.run_cleanup(74,'CHD-NOHR,H5'))
        self.assertFalse(self.run_cleanup(74,'CHD-NOHR',records={'a':120}))
        self.assertFalse(self.run_cleanup(74,'H5',records={'a':'none'},companion=True))
        self.assertTrue(self.run_cleanup(1,'CHD-NOHR',records={'a':'unknown'}))
        self.assertFalse(self.run_cleanup(1,'HR',records={'a':'none'}))

    def test_alternate_tracker(self):
        tracker='https://tracker.rainbowisland.co/announce'
        self.assertTrue(hr.chd_url(tracker))
        self.assertFalse(hr.chd_url('https://notrainbowisland.co'))
        self.assertFalse(self.run_cleanup(40,tracker=tracker))
        self.assertTrue(self.run_cleanup(40,'无HR',tracker=tracker))
        self.assertFalse(self.run_cleanup(40,'H3',tracker=tracker))

    def test_external_group_fallback(self):
        for name in ("Show-HHWEB", "Show-AAC-UBWEB.mkv", "Show-WiKi [Free]", "Show-FROGWeb"):
            self.assertTrue(self.run_cleanup(1, title=name, records={"a": "unknown"}))
            self.assertFalse(self.run_cleanup(1, "MOVIEPILOT", title=name))
            self.assertFalse(self.run_cleanup(1, "H3", title=name, companion=True))
            self.assertFalse(self.run_cleanup(80, title=name, records={"a":"H5"}))
            self.assertFalse(self.run_cleanup(80, title=name, records={"a":120}))
        self.assertFalse(self.run_cleanup(80, title="Show-HHWEB [H5]"))
        self.assertFalse(self.run_cleanup(80, "三级置顶", title="Show-HHWEB"))
        self.assertTrue(self.run_cleanup(72, "H3", title="Show-HHWEB"))
        self.assertEqual(hr.rss_hours({"title":"Show-HHWEB"}, "彩虹岛", ""),0)
        self.assertEqual(hr.rss_hours({"title":"Show-HHWEB", "hr":5}, "彩虹岛", ""),120)

    def test_official_and_ambiguous_groups(self):
        for title in ("Show-CHD", "Show-CHDWEB", "Movie-sh@CHDBits", "Movie-CHDPAD",
                      "Show-CHD-Other", "Show.WEB-DL", "Movie", "Show.Blu-Ray", "Show-HEVC"):
            self.assertFalse(self.run_cleanup(119,title=title))
            self.assertTrue(self.run_cleanup(120,title=title))

    def test_unknown_tracker(self):
        self.assertFalse(self.run_cleanup(20,tracker='',failed=True))
        self.assertTrue(self.run_cleanup(20,tracker='https://other.example/announce'))



class HubUITests(unittest.TestCase):
    def setUp(self):
        self.ui = importlib.import_module('hubtest.ui')

    def test_range_and_masking(self):
        self.assertEqual(self.ui.episode_text([1,2,3,5,9,10]),'E01–E03、E05、E09–E10')
        self.assertNotIn('example.org', self.ui.clean('https://example.org/rss?passkey=sample'))

    def test_dashboard_read_only(self):
        qb = Mock()
        qb.get_torrents.return_value = ([dict(id='a', name='test', tags=['H3'], actual_seed=3600,
            comment='', tracker='https://tracker.chdbits.xyz/', save_path='/downloads')], False)
        part = NS(service_infos={'qb':NS(instance=qb)}, _downloaders=['qb'], _check_path='',
                  build_item=lambda name, task:task)
        self.assertEqual(self.ui.inspection(part,{}),('/downloads',[(71*3600,'H3','test','彩虹岛（CHD） · tracker.chdbits.xyz')],''))
        self.assertEqual([m[0] for m in qb.method_calls],['get_torrents'])
        qb.get_torrents.return_value = ([], True)
        self.assertTrue(self.ui.inspection(part,{})[2])

    def test_group_is_independent_of_tracker(self):
        for host in ("tracker.ptchdbits.co", "tracker.rainbowisland.co", "chdbits.xyz"):
            site = self.ui.tracker_site(f"https://user:pw@{host}/secret/announce?key=private")
            self.assertEqual(site, f"彩虹岛（CHD） · {host}")
            panel = str(self.ui.protection([(432000, "unknown", "Life.is.a.Choice-HHWEB", site)], ""))
            for field in ("制作组", "HHWEB（憨憨）", "Tracker 站点", "彩虹岛（CHD）", "HR 状态", "未识别"):
                self.assertIn(field, panel)
            self.assertNotIn("private", panel)
        self.assertEqual(self.ui.release_group("Ultraman.Omega-HHWEB.mkv"), "HHWEB（憨憨）")
        self.assertEqual(self.ui.release_group("Movie.WEB-DL"), "未识别")
        self.assertEqual(self.ui.tracker_site(""), "未获取")
        self.assertEqual(self.ui.tracker_site("https://tracker.hhanclub.net/announce"), "憨憨 · tracker.hhanclub.net")

    def test_history_presentation(self):
        row = dict(title='电影', time='2026-01-01', record_id='example')
        card = self.ui.history_card('movie',row)
        self.assertIn('plugin/RssMediaHub/movie/delete_history', str(card))
        self.assertNotIn('series/delete_history',str(card))

if __name__ == '__main__':
    unittest.main()
