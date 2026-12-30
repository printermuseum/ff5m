"""Execute the full-update endpoint and real AppDeploy service dispatch.

Only the external update work, database, and system service calls are faked.
No actual printer or restart command is used.
"""

import asyncio
import configparser
import importlib.util
import json
import pathlib
import tempfile
import zipfile
import sys
import types
import unittest
from unittest.mock import patch


ROOT = pathlib.Path(__file__).parents[1]
PACKAGE = "_ff5m_test_full_update"
UPDATE_PACKAGE = PACKAGE + ".components.update_manager"
SOURCE = ROOT / ".root/moonraker/components/update_manager"


def module(name, **values):
    mod = types.ModuleType(name)
    mod.__dict__.update(values)
    sys.modules[name] = mod
    return mod


for name in (PACKAGE, PACKAGE + ".components", UPDATE_PACKAGE):
    module(name, __path__=[])
module(PACKAGE + ".utils", __path__=[], pretty_print_time=str,
       pip_utils=types.SimpleNamespace(), json_wrapper=json,
       source_info=types.SimpleNamespace(find_git_repo=lambda path: None))
module(PACKAGE + ".utils.filelock", AsyncExclusiveFileLock=object, LockTimeout=TimeoutError)
module(PACKAGE + ".common", RequestType=object)
module(UPDATE_PACKAGE + ".common", AppType=types.SimpleNamespace(WEB="web", ZIP="zip"),
       Channel=types.SimpleNamespace(STABLE="stable"),
       get_base_configuration=lambda config: config)
for name, cls in (("git_deploy", "GitDeploy"),
                  ("python_deploy", "PythonDeploy"), ("system_deploy", "PackageDeploy")):
    module(UPDATE_PACKAGE + "." + name, **{cls: type(cls, (), {})})


def load(name):
    spec = importlib.util.spec_from_file_location(UPDATE_PACKAGE + "." + name,
                                                  SOURCE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


base = load("base_deploy")
# Host tests do not depend on Moonraker's unrelated OS-discovery dependency.
with patch.dict(sys.modules, {"distro": types.SimpleNamespace(id=lambda: "", like=lambda: "")}):
    app = load("app_deploy")
sys.modules[app.__name__] = app
zip_deploy = load("zip_deploy")
manager = load("update_manager")


class ServiceBoundary:
    def __init__(self):
        self.events = []
        self.failure = None

    async def do_service_action(self, action, service):
        self.events.append((action, service))
        if service == self.failure:
            raise RuntimeError("restart failed")

    def restart_moonraker_service(self):
        self.events.append(("restart", "moonraker"))


class Server:
    error = RuntimeError

    def __init__(self):
        self.machine = ServiceBoundary()
        self.http_client = object()
        self.database = types.SimpleNamespace(
            register_local_namespace=lambda _: None,
            wrap_namespace=lambda _: {})
        self.events = []

    def lookup_component(self, name):
        return getattr(self, name)

    def is_debug_enabled(self):
        return False

    def get_event_loop(self):
        return types.SimpleNamespace(run_in_thread=asyncio.to_thread)

    def send_event(self, name, notification):
        self.events.append(notification)


class Config:
    def __init__(self, server, update_last):
        self.server = server
        self.update_last = update_last

    def get_server(self):
        return self.server

    def getboolean(self, key, default, **kwargs):
        return default

    def getint(self, key, default):
        return default

    def getlist(self, key, default, separator=None):
        return self.update_last.split(separator) if key == "update_last" else default


class Deploy(app.AppDeploy):
    """Simulated external installer; use real AppDeploy restart handling."""
    def __init__(self, server, helper, name, updated=True, services=()):
        self.server = server
        self.cmd_helper = helper
        self.name = name
        self.prefix = name + ": "
        self.updated = updated
        self.managed_services = list(services)
        self.failure = None
        self.on_update = None

    async def update(self):
        events = self.server.machine.events
        events.append(("begin", self.name))
        if self.on_update is not None:
            await self.on_update()
        if self.failure:
            raise self.failure
        events.append(("finished", self.name))
        if self.updated:
            await self.restart_service()
        return self.updated


class FullUpdateTest(unittest.IsolatedAsyncioTestCase):
    def make_manager(self, order=("forge-x", "fluidd", "mainsail", "guppyscreen"),
                     update_last="configured", forge_updated=True, moon_updated=False):
        self.server = Server()
        if update_last == "configured":
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(ROOT / "moonraker.conf")
            update_last = cfg.get("update_manager", "update_last", fallback="")
        self.um = object.__new__(manager.UpdateManager)
        self.um.server = self.server
        self.um.cmd_request_lock = asyncio.Lock()
        self.um.klippy_identified_evt = None
        self.um.kconn = types.SimpleNamespace(is_printing=lambda: False)
        self.um.cmd_helper = manager.CommandHelper(
            Config(self.server, update_last), self.um.get_updaters)
        h = self.um.cmd_helper
        self.um.updaters = {
            "moonraker": Deploy(self.server, h, "moonraker", moon_updated, ("moonraker",)),
            "klipper": base.BaseDeploy.__new__(base.BaseDeploy),
        }
        for name in order:
            services = (name,) if name in ("forge-x", "guppyscreen") else ()
            self.um.updaters[name] = Deploy(self.server, h, name,
                                           forge_updated if name == "forge-x" else True,
                                           services)
        self.events = self.server.machine.events

    async def full_update(self):
        result = await self.um._handle_full_update_request(object())
        self.assertEqual(result, "ok")
        self.assertFalse(self.um.cmd_helper.is_update_busy())
        complete = [event for event in self.server.events if event["complete"]]
        self.assertEqual(len(complete), 1)
        return complete[0]["message"]

    async def test_restart_after_all_clients_and_moonraker_in_any_order(self):
        for order in (("forge-x", "fluidd", "mainsail", "guppyscreen"),
                      ("fluidd", "guppyscreen", "forge-x", "mainsail"),
                      ("fluidd", "mainsail", "guppyscreen", "forge-x")):
            with self.subTest(order=order):
                self.make_manager(order, moon_updated=False)
                self.assertEqual(await self.full_update(), "Full Update Complete")
                self.assertEqual(self.events[-1], ("restart", "forge-x"))
                self.assertEqual(self.events.count(("restart", "forge-x")), 1)
                self.assertNotIn(("restart", "moonraker"), self.events)
                self.assertIn(("restart", "guppyscreen"), self.events)
                for name in (*order, "moonraker"):
                    self.assertIn(("finished", name), self.events)
                    if name != "forge-x":
                        self.assertLess(self.events.index(("finished", name)),
                                        self.events.index(("begin", "forge-x")))

    async def test_no_firmware_update_while_client_update_is_running(self):
        self.make_manager()
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow_update():
            entered.set()
            await release.wait()

        self.um.updaters["fluidd"].on_update = slow_update
        task = asyncio.create_task(self.full_update())
        await asyncio.wait_for(entered.wait(), 5.)
        self.assertNotIn(("begin", "forge-x"), self.events)
        self.assertNotIn(("restart", "forge-x"), self.events)
        release.set()
        await task
        self.assertEqual(self.events[-1], ("restart", "forge-x"))

    async def test_real_zip_install_is_complete_before_reboot(self):
        self.make_manager()
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            install = root / "fluidd"
            install.mkdir()
            (install / "index.html").write_text("old")
            (install / "release_info.json").write_text(json.dumps({
                "project_name": "fluidd", "project_owner": "fluidd-core",
                "version": "v1.38.1",
            }))
            d = object.__new__(zip_deploy.ZipDeploy)
            d.__dict__.update(
                server=self.server, cmd_helper=self.um.cmd_helper, name="fluidd",
                prefix="Fluidd: ", repo="fluidd-core/fluidd", owner="fluidd-core",
                project_name="fluidd", type="web", path=install, channel="stable",
                _is_valid=False, _path_writable=True, _is_fallback=False,
                _is_prerelease=False, version="?", remote_version="v1.39.0",
                dl_info=("https://example.test/fluidd.zip", "application/zip", 0),
                persistent_files=[], warnings=[], anomalies=[], managed_services=[],
                rollback_version="?", rollback_repo="?", last_error="",
                cfg_hash="test", pip_version=(),
            )
            await d._validate_release_info()
            self.assertTrue(d._is_valid)
            # Only the actual network download is replaced.
            async def download(url, content_type, path, size, progress):
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("index.html", "new")
                    archive.writestr("release_info.json", json.dumps({
                        "project_name": "fluidd", "project_owner": "fluidd-core",
                        "version": "v1.39.0",
                    }))
                    archive.writestr("assets/runtime.js", "runtime")

            self.um.cmd_helper.http_client = types.SimpleNamespace(download_file=download)
            self.um.updaters["fluidd"] = d
            original_action = self.server.machine.do_service_action
            reboot_snapshots = []

            async def action(command, service):
                if service == "forge-x":
                    reboot_snapshots.append((
                        d.version, {p.relative_to(install).as_posix(): p.read_text()
                                    for p in install.rglob("*") if p.is_file()}
                    ))
                await original_action(command, service)

            self.server.machine.do_service_action = action
            self.assertEqual(await self.full_update(), "Full Update Complete")
            self.assertEqual(len(reboot_snapshots), 1)
            version, files = reboot_snapshots[0]
            self.assertEqual(version, "v1.39.0")
            self.assertEqual(files["index.html"], "new")
            self.assertEqual(files["assets/runtime.js"], "runtime")
            self.assertEqual(json.loads(files["release_info.json"])["version"], "v1.39.0")
            self.assertEqual(self.events[-1], ("restart", "forge-x"))

    async def test_failure_in_client_never_starts_firmware_update(self):
        self.make_manager()
        self.um.updaters["fluidd"].failure = RuntimeError("download failed")
        self.assertIn("Error updating fluidd: download failed", await self.full_update())
        self.assertNotIn(("begin", "forge-x"), self.events)
        self.assertNotIn(("restart", "forge-x"), self.events)
        self.assertNotIn(("begin", "mainsail"), self.events)

    async def test_cancelled_update_does_not_reboot(self):
        self.make_manager()
        entered = asyncio.Event()

        async def slow_update():
            entered.set()
            await asyncio.Event().wait()

        self.um.updaters["fluidd"].on_update = slow_update
        task = asyncio.create_task(self.um._handle_full_update_request(object()))
        await asyncio.wait_for(entered.wait(), 5.)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.um.cmd_helper.is_update_busy())
        self.assertNotIn(("restart", "forge-x"), self.events)

    async def test_moonraker_self_update_cannot_interrupt_a_late_client(self):
        self.make_manager(moon_updated=True)
        async def late_update():
            self.assertIn(("finished", "moonraker"), self.events)
            self.assertNotIn(("restart", "moonraker"), self.events)
        self.um.updaters["forge-x"].on_update = late_update
        self.assertEqual(await self.full_update(), "Full Update Complete")
        self.assertEqual(self.events[-2:],
                         [("restart", "forge-x"), ("restart", "moonraker")])

    async def test_late_client_failure_still_restarts_updated_moonraker(self):
        self.make_manager(moon_updated=True)
        self.um.updaters["forge-x"].failure = RuntimeError("update failed")
        self.assertEqual(await self.full_update(), "Error updating forge-x: update failed")
        self.assertNotIn(("restart", "forge-x"), self.events)
        self.assertEqual(self.events[-1], ("restart", "moonraker"))

    async def test_late_clients_follow_configured_order_once(self):
        self.make_manager(
            order=("forge-x", "addon-b", "fluidd", "addon-a", "other"),
            update_last="addon-a addon-b addon-a missing forge-x")
        self.assertEqual(await self.full_update(), "Full Update Complete")
        self.assertEqual([name for event, name in self.events if event == "begin"],
                         ["fluidd", "other", "moonraker", "addon-a", "addon-b", "forge-x"])

    async def test_late_client_requiring_klipper_restart_is_rejected_before_updates(self):
        self.make_manager()
        self.um.updaters["forge-x"].managed_services.append("klipper")
        self.assertIn("cannot manage Klipper", await self.full_update())
        self.assertEqual(self.events, [])

    async def test_unchanged_firmware_leaves_moonraker_restart_intact(self):
        self.make_manager(forge_updated=False, moon_updated=True)
        self.assertEqual(await self.full_update(), "Full Update Complete")
        self.assertNotIn(("restart", "forge-x"), self.events)
        self.assertEqual(self.events[-1], ("restart", "moonraker"))

    async def test_klipper_reconnect_finishes_before_reboot(self):
        self.make_manager()
        self.server.klippy_connection = types.SimpleNamespace(unit_name="klipper")
        self.um.updaters["klipper"] = Deploy(
            self.server, self.um.cmd_helper, "klipper", True, ("klipper",))
        original_action = self.server.machine.do_service_action

        async def action(command, service):
            await original_action(command, service)
            if service == "klipper":
                # Simulate the Klipper service reconnect callback.
                self.assertIsNotNone(self.um.klippy_identified_evt)
                self.assertNotIn(("begin", "forge-x"), self.events)
                self.assertNotIn(("restart", "forge-x"), self.events)
                self.um.klippy_identified_evt.set()

        self.server.machine.do_service_action = action
        self.assertEqual(await self.full_update(), "Full Update Complete")
        self.assertIn(("restart", "klipper"), self.events)
        self.assertEqual(self.events[-1], ("restart", "forge-x"))

    async def test_single_firmware_update_still_restarts_immediately(self):
        self.make_manager()
        request = types.SimpleNamespace(get_endpoint=lambda: "/machine/update/client",
                                        get_str=lambda key: "forge-x")
        self.assertEqual(await self.um._handle_update_request(request), "ok")
        self.assertEqual(self.events, [("begin", "forge-x"), ("finished", "forge-x"),
                                       ("restart", "forge-x")])

    async def test_no_configuration_preserves_normal_service_restart_order(self):
        self.make_manager(update_last="", moon_updated=True)
        self.assertEqual(await self.full_update(), "Full Update Complete")
        self.assertLess(self.events.index(("restart", "forge-x")),
                        self.events.index(("begin", "fluidd")))
        self.assertEqual(self.events[-1], ("restart", "moonraker"))

    async def test_failed_reboot_reports_error_not_success(self):
        self.make_manager()
        self.server.machine.failure = "forge-x"
        self.assertEqual(await self.full_update(), "Error updating forge-x: restart failed")


if __name__ == "__main__":
    unittest.main()
