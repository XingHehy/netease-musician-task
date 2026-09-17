"""使用隔离 SQLite 和本地页面验证任务故障，不访问真实账号或发送通知。"""

import atexit
import base64
import io
import json
import os
import tempfile
import threading
import time
import unittest
import wave
from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

temporary = tempfile.TemporaryDirectory(prefix="netease-regression-")
atexit.register(temporary.cleanup)
for key, suffix in {
    "APP_DATA_DIR": "data", "APP_DB_PATH": "app.db", "APP_LOG_DIR": "logs",
    "PLAYWRIGHT_PROFILE_BASEDIR": "profiles", "APP_DEBUG_DIR": "debug",
}.items():
    os.environ[key] = os.path.join(temporary.name, suffix)

from playwright.sync_api import sync_playwright
from apscheduler.triggers.date import DateTrigger
from app import db, repository as repo, runner
from app.browser import tasks
from app.browser.helpers import first_with_selector

db.init_db()


class BrowserRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True, args=["--no-sandbox"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.page.set_default_timeout(3000)
        self.page.set_default_navigation_timeout(3000)

    def tearDown(self):
        self.page.close()

    def test_finds_control_in_late_iframe(self):
        self.page.set_content("""<script>setTimeout(() => {
            const frame = document.createElement('iframe');
            frame.srcdoc = '<button id="ready" style="display:none">ready</button><script>' +
                'setTimeout(() => document.querySelector("#ready").style.display="block", 250)' +
                '<' + '/script>';
            document.body.append(frame);
        }, 250);</script>""")
        scope = first_with_selector(self.page, "#ready", timeout=2500)
        self.assertIsNot(scope, self.page)
        self.assertTrue(scope.locator("#ready").is_visible())

    def test_missing_control_has_bounded_wait(self):
        started = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, "#missing"):
            first_with_selector(self.page, "#missing", timeout=200)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_publish_with_busy_network_and_editor_in_other_frame(self):
        shared = []
        pending = []
        root = """<script>
            fetch('/busy');
            function openEditor() { setTimeout(() => {
                document.body.insertAdjacentHTML('beforeend',
                    '<textarea class="u-txt area j-flag" placeholder="一起聊聊吧~"></textarea>' +
                    '<a id="addmusic">给笔记配上音乐</a>');
                document.querySelector('#addmusic').onclick = () => {
                    const frame = document.createElement('iframe');
                    frame.src = '/music'; document.body.append(frame);
                };
            }, 200); }
            function pickMusic() {
                document.body.insertAdjacentHTML('beforeend',
                    '<a class="u-btn2 u-btn2-2 u-btn2-w2 j-flag" data-action="share">分享</a>');
                document.querySelector('[data-action=share]').onclick = () =>
                    fetch('/weapi/share/friends/resource', {method:'POST'});
            }
            </script><iframe src="/publisher"></iframe>"""
        publisher = """<script>setTimeout(() => document.body.innerHTML =
            '<button id="pubEvent" onclick="parent.openEditor()">发笔记</button>', 200);</script>"""
        music = """<div class="m-lysearch"><input class="u-txt txt j-flag"></div>
            <div class="srchlist"></div><script>
            document.querySelector('input').onkeydown = event => {
                if (event.key === 'Enter') setTimeout(() => document.querySelector('.srchlist').innerHTML =
                    '<li class="sitm" onclick="parent.pickMusic()">本地测试歌曲</li>', 200);
            };</script>"""

        def route_request(route):
            path = urlsplit(route.request.url).path
            if path == "/busy":
                pending.append(route)
                return  # 保留未完成请求，重现 networkidle 无法满足的页面。
            if path == "/weapi/share/friends/resource":
                shared.append(route.request.method)
                route.fulfill(content_type="application/json", body='{"code":200,"event":{"id":123}}')
                return
            route.fulfill(content_type="text/html; charset=utf-8", body={"/friend": root, "/publisher": publisher, "/music": music}.get(path, ""))

        self.page.route("**/*", route_request)
        try:
            with patch.object(tasks.S, "FRIEND_URL", "http://fixture.test/friend"), \
                    patch.object(tasks, "_delete_event"), patch.object(tasks.time, "sleep"):
                result = tasks._publish_on_page(self.page, None, "本地测试草稿")
        finally:
            for route in pending:
                route.abort()
        self.assertTrue(result["ok"], result)
        self.assertEqual(shared, ["POST"])
        self.assertEqual(self.page.locator("textarea").input_value(), "本地测试草稿")

    def test_daily_checkin_in_iframe_confirmed_by_response(self):
        def route_request(route):
            path = urlsplit(route.request.url).path
            if path == "/weapi/point/dailyTask":
                route.fulfill(content_type="application/json", body='{"code":200}')
            elif path == "/discover":
                route.fulfill(content_type="text/html; charset=utf-8", body="""<a class="sign u-btn2" data-action="checkin"
                    onclick="fetch('/weapi/point/dailyTask',{method:'POST'})">签 到</a>""")
            else:
                route.fulfill(content_type="text/html; charset=utf-8", body='<a class="u-btn2-dis">其他按钮</a><iframe src="/discover"></iframe>')

        self.page.route("**/*", route_request)
        with patch.object(tasks.S, "DAILY_HOME_URL", "http://fixture.test/"):
            result = tasks._do_daily_task(self.page, None)
        self.assertEqual(result, {"ok": True, "message": "签到成功"})

    def test_daily_already_signed_after_reload(self):
        self.page.route("**/*", lambda route: route.fulfill(
            content_type="text/html; charset=utf-8",
            body='<a class="u-btn2-dis">其他按钮</a><div class="btnwrap"><a class="u-btn2 u-btn2-dis"><i>已签到</i></a></div>',
        ))
        with patch.object(tasks.S, "DAILY_HOME_URL", "http://fixture.test/"):
            result = tasks._do_daily_task(self.page, None)
        self.assertEqual(result, {"ok": True, "message": "今日已签到"})

    def test_detached_audio_end_survives_progress_reset(self):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            output.writeframes(b"\0\0" * 4000)
        audio = base64.b64encode(buffer.getvalue()).decode("ascii")
        self.page.set_content(f"""<button onclick="playDetached()">播放</button><script>
            function playDetached() {{
                const audio = new Audio('data:audio/wav;base64,{audio}');
                window.fixtureAudio = audio;
                audio.onended = () => {{ audio.currentTime = 0; document.body.dataset.ended = '1'; }};
                audio.play();
            }}
            </script>""")
        session, state = tasks._track_media_end(self.page)
        events = []
        session.on("Media.playerEventsAdded", lambda payload: events.extend(
            {key: value for key, value in json.loads(entry["value"]).items() if key in {"event", "duration"}}
            for entry in payload.get("events", [])
        ))
        try:
            self.page.locator("button").click()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and state["ended_ms"] == 0:
                self.page.wait_for_timeout(100)
        finally:
            session.detach()
        self.assertEqual(self.page.locator("audio").count(), 0)
        self.assertEqual(self.page.locator("body").get_attribute("data-ended"), "1")
        self.assertEqual(tasks._read_playback_state(self.page)["cur"], 0)
        self.assertAlmostEqual(state["ended_ms"], 500, delta=10, msg=repr({"state": state, "events": events}))


class ResultRegressions(unittest.TestCase):
    def test_publish_or_new_tab_failure_preserves_checkin(self):
        signed = {"ok": True, "musician_checkin": {"ok": True}, "daily_checkin": {"ok": True}}
        for fail_new_tab in (False, True):
            with self.subTest(fail_new_tab=fail_new_tab):
                context, page = MagicMock(), MagicMock()
                context.cookies.return_value = []
                if fail_new_tab:
                    context.new_page.side_effect = TimeoutError("tab timeout")
                with patch.object(tasks, "run_with_context", return_value=nullcontext((context, page))), \
                        patch.object(tasks, "_validate_session", return_value=True), \
                        patch.object(tasks, "_checkin_on_page", return_value=signed), \
                        patch.object(tasks, "_publish_on_page", side_effect=TimeoutError("publish timeout")):
                    result = tasks.do_daily_run("unused", None, run_interval=True)
                self.assertIs(result["checkin"], signed)
                self.assertFalse(result["interval"]["ok"])
                self.assertFalse(result["ok"])

    def test_daily_exception_preserves_musician_checkin(self):
        with patch.object(tasks, "_capture_cycle_missions", return_value=[]), \
                patch.object(tasks, "_musician_signed_result", return_value={"ok": True, "message": "今日已签到"}), \
                patch.object(tasks, "_do_daily_task", side_effect=RuntimeError("daily timeout")):
            result = tasks._checkin_on_page(MagicMock(), None)
        self.assertTrue(result["musician_checkin"]["ok"])
        self.assertFalse(result["daily_checkin"]["ok"])

    def test_no_targets_is_logged_without_notification_channel(self):
        account = {"id": 501, "nickname": "测试", "enabled": 1, "local_listen_enabled": 1,
                   "monthly_sends": 0, "month_tag": None, "profile_dir": "unused"}
        with patch.object(repo, "get_account", return_value=account), \
                patch.object(runner, "send_configured_notification") as notify:
            runner.run_selected(501, ["local_listen"])
        notify.assert_not_called()
        messages = [entry["message"] for entry in repo.list_logs(501)]
        self.assertTrue(any("本地互助听歌：没有可播放的互助目标" in line for line in messages))
        self.assertTrue(any("未配置通知渠道" in line for line in messages))

    def test_batch_preserves_browser_failure_reason(self):
        account = {"id": 502, "local_listen_enabled": 1, "profile_dir": "unused"}
        jobs = [{"target": {"id": 503, "nickname": "目标"}, "item_id": "1"}]
        with patch.object(repo, "get_account", return_value=account), \
                patch.object(runner, "_build_local_listen_jobs", return_value=jobs), \
                patch.object(runner, "_run_blocking", side_effect=RuntimeError("browser failed")):
            result = runner.run_local_listen_batch(502, 1)
        self.assertFalse(result["ok"])
        self.assertIn("browser failed", result["message"])

    def test_scheduled_accounts_execute_serially(self):
        from app import scheduler as scheduling

        scheduler = scheduling.scheduler
        accounts = [
            {"id": 1, "nickname": "音乐人", "enabled": 1, "account_role": "musician", "run_time": "09:30", "local_listen_enabled": 1},
            {"id": 2, "nickname": "播放账号", "enabled": 1, "account_role": "player", "local_listen_enabled": 1},
        ]
        lock, done = threading.Lock(), threading.Event()
        state = {"active": 0, "maximum": 0, "finished": []}

        def work(job_id):
            with lock:
                state["active"] += 1
                state["maximum"] = max(state["maximum"], state["active"])
            time.sleep(0.15)
            with lock:
                state["active"] -= 1
                state["finished"].append(job_id)
                if len(state["finished"]) == 3:
                    done.set()

        scheduler.start(paused=True)
        try:
            with patch.object(repo, "list_accounts", return_value=accounts), \
                    patch.object(scheduling, "cleanup_expired_logs"):
                scheduling.reschedule_all()
            scheduler.remove_job("cleanup_expired_logs")
            when = datetime.now(scheduler.timezone) + timedelta(milliseconds=100)
            for job in scheduler.get_jobs():
                job.modify(func=work, args=[job.id])
                job.reschedule(trigger=DateTrigger(run_date=when))
            scheduler.resume()
            self.assertTrue(done.wait(5), state)
            self.assertEqual(state["maximum"], 1)
            self.assertEqual(len(set(state["finished"])), 3)
        finally:
            scheduler.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
