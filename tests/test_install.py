"""install.sh, uninstall.sh and scripts/release.sh (WP-07, ADR-017).

Everything runs against scratch folders: a dummy app (never opened) served by a
local test file server on 127.0.0.1 with a free port, a scratch HOME and a
scratch Applications folder, through the scripts' test-only AAM_TEST_*
variables. Nothing touches /Applications, the real home folder or a running
copy of the real app.
"""

import functools
import hashlib
import http.server
import os
import plistlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = os.path.join(ROOT, "install.sh")
UNINSTALL = os.path.join(ROOT, "uninstall.sh")
RELEASE = os.path.join(ROOT, "scripts", "release.sh")
DUMMY = "AAM Test Dummy"
DUMMY_ID = "local.aam-test-dummy"
VERSION = "0.1.0"
ZIP = "AI-Agent-Monitoring-%s.zip" % VERSION


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _make_dummy_app(parent, marker):
    app = os.path.join(parent, DUMMY + ".app")
    macos = os.path.join(app, "Contents", "MacOS")
    os.makedirs(macos)
    exe = os.path.join(macos, "AIAgentMonitoring")
    with open(exe, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(exe, 0o755)
    with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleIdentifier": DUMMY_ID, "CFBundleName": DUMMY}, f)
    with open(os.path.join(app, "Contents", "marker"), "w") as f:
        f.write(marker)
    return app


def _publish(folder, app, tamper=False, bad_sum=False):
    os.makedirs(folder)
    zpath = os.path.join(folder, ZIP)
    subprocess.run(["ditto", "-c", "-k", "--keepParent", app, zpath], check=True)
    with open(zpath, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if tamper:
        with open(zpath, "ab") as f:
            f.write(b"changed")
    with open(zpath + ".sha256", "w") as f:
        f.write(("not-a-checksum" if bad_sum else digest) + "  " + ZIP + "\n")


@unittest.skipUnless(sys.platform == "darwin", "macOS installer")
class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aam-install-test.")
        build = os.path.join(cls.tmp, "build")
        os.makedirs(build)
        app = _make_dummy_app(build, "new")
        served = os.path.join(cls.tmp, "served")
        _publish(os.path.join(served, "good"), app)
        _publish(os.path.join(served, "tampered"), app, tamper=True)
        _publish(os.path.join(served, "badsum"), app, bad_sum=True)
        handler = functools.partial(_Quiet, directory=served)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.case = tempfile.mkdtemp(dir=self.tmp)
        self.home = os.path.join(self.case, "home")
        self.apps = os.path.join(self.case, "Applications")
        os.makedirs(self.home)
        os.makedirs(self.apps)

    def tearDown(self):
        os.chmod(self.apps, 0o755)
        shutil.rmtree(self.case, ignore_errors=True)

    def env(self, release="good", **extra):
        env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": self.home,
            "CFFIXED_USER_HOME": self.home,
            "TMPDIR": self.case,
            "LANG": "en_GB.UTF-8",
            "AAM_TEST_BASE_URL": "http://127.0.0.1:%d/%s/" % (self.port, release),
            "AAM_TEST_APPS_DIR": self.apps,
            "AAM_TEST_APP_NAME": DUMMY,
            "AAM_TEST_BUNDLE_ID": DUMMY_ID,
            "AAM_TEST_NO_OPEN": "1",
        }
        env.update(extra)
        return env

    def run_script(self, script, env, args=(), stdin=""):
        return subprocess.run(["/bin/bash", script] + list(args), env=env, input=stdin,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120,
                              start_new_session=True)

    def run_piped(self, text, env):
        """`... | bash`: the script arrives on stdin, as with curl.
        start_new_session detaches from any controlling terminal, so /dev/tty
        prompts get no answer even when the suite is run from a real terminal."""
        return subprocess.run(["/bin/bash"], env=env, input=text, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=120,
                              start_new_session=True)

    def stub_dir(self, **scripts):
        """A folder of stub commands, put first on PATH."""
        d = os.path.join(self.case, "stubs")
        os.makedirs(d, exist_ok=True)
        for name, body in scripts.items():
            path = os.path.join(d, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(path, 0o755)
        return d

    def start_dummy(self, ignore_term=False):
        """Run a process whose executable lives in the installed dummy bundle
        (a copy of /bin/sleep), so the scripts see "a running copy"."""
        exe = os.path.join(self.installed(), "Contents", "MacOS", "AIAgentMonitoring")
        # A tiny sleeper compiled here, not a copy of /bin/sleep: Apple's binaries are
        # arm64e, and some Macs (the GitHub runners) kill an ad-hoc re-signed arm64e
        # copy at launch. cc output is plain arm64/x86_64 and signed ad hoc by the linker.
        src = os.path.join(self.case, "sleeper.c")
        with open(src, "w") as f:
            f.write("#include <stdlib.h>\n#include <unistd.h>\n"
                    "int main(int c, char **v) { sleep(c > 1 ? atoi(v[1]) : 60); return 0; }\n")
        subprocess.run(["cc", "-O0", "-o", exe, src], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Started through a shell that exits at once, so the dummy is re-parented to
        # launchd, which reaps it the moment it exits (as with the real app). A
        # direct child would linger as a zombie and still look "running".
        trap = "trap '' TERM; " if ignore_term else ""
        out = subprocess.run(["/bin/sh", "-c", trap + '"$0" 60 >/dev/null 2>&1 & echo $!', exe],
                             stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
        pid = int(out.strip())
        self.addCleanup(self._kill, pid)
        time.sleep(0.3)
        self.assertTrue(self._alive(pid), "dummy process did not start")
        return pid

    @staticmethod
    def _alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _kill(self, pid):
        if self._alive(pid):
            os.kill(pid, signal.SIGKILL)

    def _gone_within(self, pid, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not self._alive(pid):
                return True
            time.sleep(0.1)
        return False

    def marker(self, apps=None):
        with open(os.path.join(self.installed(apps), "Contents", "marker")) as f:
            return f.read()

    def leftovers(self):
        return [n for n in os.listdir(self.apps) if n.startswith(".")]

    def installed(self, apps=None):
        return os.path.join(apps or self.apps, DUMMY + ".app")

    # install.sh

    def test_installs_verified_app(self):
        r = self.run_script(INSTALL, self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Checksum OK.", r.stdout)
        self.assertIn("Installed: " + self.installed(), r.stdout)
        self.assertIn("uninstall.sh | bash", r.stdout)
        with open(os.path.join(self.installed(), "Contents", "marker")) as f:
            self.assertEqual(f.read(), "new")
        # temp folder removed by the trap
        self.assertEqual([n for n in os.listdir(self.case) if n.startswith("aam-install.")], [])

    def test_replaces_existing_copy(self):
        _make_dummy_app(self.apps, "old")
        r = self.run_script(INSTALL, self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.installed(), "Contents", "marker")) as f:
            self.assertEqual(f.read(), "new")

    def test_refuses_tampered_zip(self):
        _make_dummy_app(self.apps, "old")
        r = self.run_script(INSTALL, self.env(release="tampered"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("checksum mismatch", r.stderr)
        self.assertNotIn("Installed:", r.stdout)
        with open(os.path.join(self.installed(), "Contents", "marker")) as f:
            self.assertEqual(f.read(), "old")   # existing copy untouched

    def test_refuses_bad_checksum_file(self):
        r = self.run_script(INSTALL, self.env(release="badsum"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a SHA-256 checksum", r.stderr)
        self.assertFalse(os.path.exists(self.installed()))

    def test_missing_download_fails(self):
        r = self.run_script(INSTALL, self.env(release="nothing-here"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not download", r.stderr)
        self.assertFalse(os.path.exists(self.installed()))

    def test_test_base_url_must_be_local(self):
        for url in ("https://example.com/x/", "http://192.168.1.2:80/x/", "http://127.0.0.1.example.com/x/",
                    "file:///etc/", "http://127.0.0.1:8@example.com/x/", "http://localhost:80/a?b"):
            r = self.run_script(INSTALL, self.env(AAM_TEST_BASE_URL=url))
            self.assertEqual(r.returncode, 1, url)
            self.assertIn("tests only", r.stderr)

    def test_rejects_bad_version(self):
        for v in ("1.0;rm", "../1", "1..2", "v1.0", ".1"):
            r = self.run_script(INSTALL, self.env(AAM_VERSION=v))
            self.assertEqual(r.returncode, 1, v)
            self.assertIn("AAM_VERSION", r.stderr)

    def test_rejects_odd_app_name(self):
        r = self.run_script(INSTALL, self.env(AAM_TEST_APP_NAME='x" to quit'))
        self.assertEqual(r.returncode, 1)
        self.assertIn("AAM_TEST_APP_NAME", r.stderr)

    def test_falls_back_to_home_applications(self):
        os.chmod(self.apps, stat.S_IRUSR | stat.S_IXUSR)
        r = self.run_script(INSTALL, self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not writable", r.stdout)
        self.assertTrue(os.path.isdir(self.installed(os.path.join(self.home, "Applications"))))
        self.assertFalse(os.path.exists(self.installed()))

    def test_missing_command_line_tools(self):
        r = self.run_script(INSTALL, self.env(AAM_TEST_NO_CLT="1"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Command Line Tools", r.stdout)
        self.assertIn("re-run this command when it finishes", r.stderr)
        self.assertFalse(os.path.exists(self.installed()))

    def test_piped_full_install(self):
        _make_dummy_app(self.apps, "old")
        with open(INSTALL) as f:
            r = self.run_piped(f.read(), self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marker(), "new")
        self.assertEqual(self.leftovers(), [])

    def test_truncated_install_does_nothing(self):
        with open(INSTALL) as f:
            lines = f.read().splitlines(True)
        self.assertEqual(lines[-1].strip(), 'main "$@"')
        _make_dummy_app(self.apps, "old")
        for n in range(len(lines)):
            r = self.run_piped("".join(lines[:n]), self.env())
            self.assertNotIn("Installed:", r.stdout, "cut at %d" % n)
            self.assertNotIn("Downloading", r.stdout, "cut at %d" % n)
            self.assertEqual(self.marker(), "old", "cut at %d" % n)
            self.assertEqual(self.leftovers(), [], "cut at %d" % n)

    def test_swap_restores_old_copy_when_move_fails(self):
        _make_dummy_app(self.apps, "old")
        # second mv (stage -> destination) fails; the restore mv must still work
        stubs = self.stub_dir(mv='case "$1" in *.new-*) exit 1;; esac\nexec /bin/mv "$@"\n')
        r = self.run_script(INSTALL, self.env(PATH=stubs + ":/usr/bin:/bin:/usr/sbin:/sbin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("old copy was put back", r.stderr)
        self.assertEqual(self.marker(), "old")
        self.assertEqual(self.leftovers(), [])   # stage removed by the trap

    def test_production_download_is_https_only(self):
        log = os.path.join(self.case, "curl-args")
        stubs = self.stub_dir(curl='printf "%%s\\n" "$@" >> "%s"\nexit 22\n' % log)
        env = self.env(PATH=stubs + ":/usr/bin:/bin:/usr/sbin:/sbin")
        del env["AAM_TEST_BASE_URL"]
        r = self.run_script(INSTALL, env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not download https://github.com/haier7611/ai-agent-monitoring/releases/download/v",
                      r.stderr)
        with open(log) as f:
            args = f.read().split("\n")
        for flag, value in (("--proto", "=https"), ("--proto-redir", "=https")):
            self.assertIn(flag, args)
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertIn("--tlsv1.2", args)
        self.assertIn("--fail", args)
        self.assertFalse(os.path.exists(self.installed()))

    def test_quits_running_copy(self):
        _make_dummy_app(self.apps, "old")
        pid = self.start_dummy()
        log = os.path.join(self.case, "osa-args")
        # stub osascript: records the request and "quits" the dummy as the app would
        stubs = self.stub_dir(osascript='printf "%%s\\n" "$@" >> "%s"\nkill -TERM %d\n' % (log, pid))
        r = self.run_script(INSTALL, self.env(PATH=stubs + ":/usr/bin:/bin:/usr/sbin:/sbin"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Quitting the running copy", r.stdout)
        with open(log) as f:
            self.assertIn('tell application "%s" to quit' % DUMMY, f.read())
        self.assertTrue(self._gone_within(pid, 5))
        self.assertEqual(self.marker(), "new")

    def test_refuses_to_replace_copy_that_will_not_quit(self):
        _make_dummy_app(self.apps, "old")
        pid = self.start_dummy(ignore_term=True)
        stubs = self.stub_dir(osascript="exit 0\n")   # quit request ignored
        r = self.run_script(INSTALL, self.env(PATH=stubs + ":/usr/bin:/bin:/usr/sbin:/sbin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("still running", r.stderr)
        self.assertTrue(self._alive(pid))       # SIGTERM was sent and ignored
        self.assertEqual(self.marker(), "old")  # nothing swapped
        self.assertEqual(self.leftovers(), [])

    # uninstall.sh

    def _seed_data(self):
        data = os.path.join(self.home, "Library", "Application Support", "AI Agent Monitoring")
        os.makedirs(data)
        with open(os.path.join(data, "token"), "w") as f:
            f.write("x")
        prefs = os.path.join(self.home, "Library", "Preferences")
        os.makedirs(prefs)
        plist = os.path.join(prefs, DUMMY_ID + ".plist")
        with open(plist, "wb") as f:
            plistlib.dump({"loginItemDefaultApplied": True}, f)
        return data, plist

    def test_uninstall_keeps_access_code_unless_asked(self):
        self.assertEqual(self.run_script(INSTALL, self.env()).returncode, 0)
        data, plist = self._seed_data()
        r = self.run_script(UNINSTALL, self.env(), stdin="n\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[y/N]", r.stdout)
        self.assertFalse(os.path.exists(self.installed()))
        self.assertTrue(os.path.exists(data))
        self.assertTrue(os.path.exists(plist))
        # no answer at all (EOF) also keeps it
        r = self.run_script(UNINSTALL, self.env(), stdin="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(data))

    def test_uninstall_deletes_on_yes(self):
        self.assertEqual(self.run_script(INSTALL, self.env()).returncode, 0)
        data, plist = self._seed_data()
        r = self.run_script(UNINSTALL, self.env(), stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.installed()))
        self.assertFalse(os.path.exists(data))
        self.assertFalse(os.path.exists(plist))

    def test_uninstall_yes_flag_and_home_applications(self):
        home_apps = os.path.join(self.home, "Applications")
        os.makedirs(home_apps)
        _make_dummy_app(home_apps, "old")
        data, _ = self._seed_data()
        r = self.run_script(UNINSTALL, self.env(), args=["--yes"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("[y/N]", r.stdout)
        self.assertFalse(os.path.exists(self.installed(home_apps)))
        self.assertFalse(os.path.exists(data))

    def test_piped_full_uninstall_without_terminal_keeps_data(self):
        _make_dummy_app(self.apps, "old")
        data, _ = self._seed_data()
        with open(UNINSTALL) as f:
            r = self.run_piped(f.read(), self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[y/N]", r.stdout)
        self.assertFalse(os.path.exists(self.installed()))
        self.assertTrue(os.path.exists(data))

    def test_truncated_uninstall_does_nothing(self):
        with open(UNINSTALL) as f:
            lines = f.read().splitlines(True)
        self.assertEqual(lines[-1].strip(), 'main "$@"')
        _make_dummy_app(self.apps, "old")
        data, plist = self._seed_data()
        for n in range(len(lines)):
            r = self.run_piped("".join(lines[:n]), self.env())
            self.assertNotIn("Removed", r.stdout, "cut at %d" % n)
            self.assertTrue(os.path.isdir(self.installed()), "cut at %d" % n)
            self.assertTrue(os.path.exists(data), "cut at %d" % n)
            self.assertTrue(os.path.exists(plist), "cut at %d" % n)

    def test_uninstall_quits_running_copy(self):
        _make_dummy_app(self.apps, "old")
        pid = self.start_dummy()
        stubs = self.stub_dir(osascript="kill -TERM %d\n" % pid)
        r = self.run_script(UNINSTALL, self.env(PATH=stubs + ":/usr/bin:/bin:/usr/sbin:/sbin"), stdin="n\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Quitting", r.stdout)
        self.assertTrue(self._gone_within(pid, 5))
        self.assertFalse(os.path.exists(self.installed()))

    def test_uninstall_rejects_unknown_option(self):
        r = self.run_script(UNINSTALL, self.env(), args=["--force"])
        self.assertEqual(r.returncode, 1)


@unittest.skipUnless(sys.platform == "darwin", "macOS scripts")
class ReleaseScriptTests(unittest.TestCase):
    def run_release(self, *args):
        return subprocess.run(["/bin/bash", RELEASE] + list(args), cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)

    def test_fails_fast_on_version_mismatch(self):
        r = self.run_release("9.9.9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("expected 9.9.9", r.stderr)
        self.assertNotIn("== Python tests", r.stdout)   # nothing slow ran

    def test_rejects_bad_version_and_usage(self):
        self.assertEqual(self.run_release("1.0;x").returncode, 1)
        self.assertEqual(self.run_release().returncode, 1)

    def test_refuses_dirty_tree_without_allow_dirty(self):
        st = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, stdout=subprocess.PIPE,
                            universal_newlines=True)
        if st.returncode != 0 or not st.stdout.strip():
            self.skipTest("working tree is clean (the check would go on to a full release run)")
        r = self.run_release(VERSION)
        self.assertEqual(r.returncode, 1)
        self.assertIn("uncommitted changes", r.stderr)
        self.assertNotIn("== Python tests", r.stdout)

    def test_usage_errors(self):
        self.assertEqual(self.run_release("0.1.0", "0.2.0").returncode, 1)
        self.assertEqual(self.run_release("--bogus", "0.1.0").returncode, 1)

    def test_versions_agree(self):
        def grab(path, prefix):
            with open(os.path.join(ROOT, path)) as f:
                for line in f:
                    if line.strip().startswith(prefix):
                        return line.split('"')[1]
        with open(os.path.join(ROOT, "menubar", "Info.plist"), "rb") as f:
            plist = plistlib.load(f)
        found = {
            grab("pyproject.toml", "version = "),
            grab("ai_agent_monitoring/__init__.py", "__version__ = "),
            grab("install.sh", "PINNED_VERSION="),
            plist["CFBundleShortVersionString"],
        }
        self.assertEqual(found, {VERSION})
        with open(os.path.join(ROOT, "CHANGELOG.md")) as f:
            self.assertIn("\n## [%s]" % VERSION, f.read())

    def test_scripts_parse(self):
        for script in (INSTALL, UNINSTALL, RELEASE):
            r = subprocess.run(["/bin/bash", "-n", script], stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(r.returncode, 0, script + r.stderr)
        sc = shutil.which("shellcheck")
        if sc:
            r = subprocess.run([sc, INSTALL, UNINSTALL, RELEASE], stdout=subprocess.PIPE,
                               universal_newlines=True)
            self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
