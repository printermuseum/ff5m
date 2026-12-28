"""Exercise the interrupted and requested stock boot paths on real printer configs."""

import configparser
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("Adventurer5M", "Adventurer5MPro")


class EmergencyStockConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "opt/config"
        self.mod = self.cfg / "mod"
        self.runtime = self.root / "tmp"
        self.runtime.mkdir()
        self.shell = self.mod / ".shell"
        self.printer = self.cfg / "printer.cfg"
        self.base = self.cfg / "printer.base.cfg"
        self.skip_log = self.cfg / "mod_data/log/skip.log"

        def local_paths(text):
            return text.replace("/tmp/", str(self.runtime) + "/").replace("/opt/config", str(self.cfg))

        shutil.copytree(ROOT / ".cfg", self.mod / ".cfg")
        for path in (self.mod / ".cfg").glob("*.json"):
            path.write_text(local_paths(path.read_text()))
        (self.mod / ".py").symlink_to(ROOT / ".py")
        for name in ("S00init", "S55boot", "boot/boot_mode.sh", "init-main.sh",
                     "commands/zdisplay.sh", "common.sh"):
            src = ROOT / ".shell" / name
            dst = self.shell / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(local_paths(src.read_text()))
            dst.chmod(0o755)
        (self.shell / "klipper_overlay.sh").touch()
        with (self.shell / "common.sh").open("a") as out:
            out.write("""
mount_data_partition() { :; }
mount() { :; }
umount() { :; }
init_chroot() { return "${CHROOT_FAIL:-0}"; }
dispose_chroot() { :; }
sync() { :; }
logged() { cat >/dev/null; }
chroot() { [ "$2" = /bin/python3 ] || return 1; shift 2; "$HOST_PY" "$@"; }
""")
        zconf = self.shell / "commands/zconf.sh"
        zconf.write_text('#!/bin/sh\ncase "$3" in display) echo "$SCREEN";; tune_config) echo "$TUNING";; esac\n')
        zconf.chmod(0o755)

    def sh(self, script, **env):
        result = subprocess.run(["bash", "-ec", script], cwd=self.shell, capture_output=True,
                                text=True, timeout=15, env={**os.environ, "HOST_PY": sys.executable,
                                "SCREEN": "FEATHER", "TUNING": "0", **env})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def stock(self, model):
        defaults = ROOT / ".cfg/default/printer" / model
        for path in (self.printer, self.base):
            shutil.copyfile(defaults / path.name, path)
        self.base.write_text(self.base.read_text().replace("pid_Kp: 32.79", "pid_Kp: 48.21"))

    def emergency(self, **env):
        self.sh('source ./S00init; touch "$BOOT_FAILURE_F"; sync() { :; }; boot_guard_main start')
        self.sh("./S55boot start", **env)
        return self.skip_log.read_text()

    def test_interrupted_first_boot_keeps_both_factory_files(self):
        for model in MODELS:
            with self.subTest(model=model):
                self.stock(model)
                with self.printer.open("a") as out:
                    out.write("\n[include local.cfg]\n")
                (self.cfg / "local.cfg").touch()
                original = self.printer.read_bytes(), self.base.read_bytes()
                log = self.emergency()
                self.assertIn("configuration is ready", log)
                self.assertEqual((self.printer.read_bytes(), self.base.read_bytes()), original)

    def test_all_current_screens_round_trip_with_calibration(self):
        for model in MODELS:
            for index, screen in enumerate(("FEATHER", "STOCK", "GUPPY", "HEADLESS")):
                with self.subTest(model=model, screen=screen):
                    self.stock(model)
                    self.printer.write_text(self.printer.read_text() +
                        "\n#*# <---------------------- SAVE_CONFIG ---------------------->\n"
                        "#*# [heater_bed]\n#*# pid_ki = 7.18\n")
                    settings = dict(SCREEN=screen, TUNING=str(index % 2))
                    self.sh("source ./init-main.sh; fix_config", **settings)
                    self.assertIn(f"[include ./mod/config/{screen.lower()}.cfg]", self.printer.read_text())
                    self.assertIn("[controller_fan driver_fan]", self.base.read_text())
                    self.assertIn("configuration is ready", self.emergency())
                    root, base = self.printer.read_text(), self.base.read_text()
                    self.assertEqual([s for s in root.splitlines() if s.startswith("[include ")],
                                     ["[include printer.base.cfg]"])
                    self.assertNotIn("[led chamber_light]", root)
                    self.assertNotIn("[controller_fan driver_fan]", base)
                    self.assertIn("[led chamber_led]\nwhite_pin: PA8", base)
                    self.assertIn("[fan_generic pcb_fan]\npin: PB7", base)
                    self.assertIn("pid_Kp: 48.21", root)
                    self.assertIn("#*# pid_ki = 7.18", root)
                    self.assertNotIn("[heater_bed]", base)
                    self.emergency()
                    self.assertEqual((self.printer.read_text(), self.base.read_text()), (root, base))
                    self.sh("source ./init-main.sh; fix_config", **settings)
                    self.assertIn(f"[include ./mod/config/{screen.lower()}.cfg]", self.printer.read_text())
                    self.assertIn("pid_Kp: 48.21", self.printer.read_text())
                    self.assertIn("[controller_fan driver_fan]", self.base.read_text())

    def test_retry_after_second_batch_operation_fails(self):
        self.stock(MODELS[1])
        self.sh("source ./init-main.sh; fix_config")
        defaults = self.mod / ".cfg/data.restore.base.cfg"
        saved = defaults.read_bytes()
        defaults.unlink()
        self.assertIn("Stock screen setup failed", self.emergency())
        root = self.printer.read_bytes()
        self.assertNotIn(b"[include ./mod/config/", root)
        self.assertIn("[controller_fan driver_fan]", self.base.read_text())
        defaults.write_bytes(saved)
        self.assertIn("configuration is ready", self.emergency())
        self.assertEqual(root, self.printer.read_bytes())
        self.assertNotIn("[controller_fan driver_fan]", self.base.read_text())
        self.assertIn("[fan_generic pcb_fan]", self.base.read_text())

    def test_hard_skip_always_restores_stock(self):
        for model in MODELS:
            with self.subTest(model=model):
                self.stock(model)
                self.sh("source ./init-main.sh; fix_config")
                self.sh('source boot/boot_mode.sh; forge_x_publish_stock_mode stock-hard; ./S55boot start')
                root, base = self.printer.read_text(), self.base.read_text()
                self.assertNotIn("[include ./mod/config/", root)
                self.assertNotIn("[led chamber_light]", root)
                self.assertNotIn("[controller_fan driver_fan]", base)
                self.assertIn("[led chamber_led]\nwhite_pin: PA8", base)
                self.assertIn("[fan_generic pcb_fan]\npin: PB7", base)
                self.assertIn("configuration is ready", self.skip_log.read_text())

    def test_formatted_managed_sections_and_includes_recover_then_restore_mod(self):
        def read_config(path):
            parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
            parser.read(path)
            return {name: dict(parser[name]) for name in parser.sections()}

        for model in MODELS:
            with self.subTest(model=model):
                self.stock(model)
                self.sh("source ./init-main.sh; fix_config")
                self.printer.write_text(self.printer.read_text()
                    .replace("[include ./mod/config/feather.cfg]", "[include mod/config/feather.cfg] # note")
                    .replace("[include ./mod_data/user.cfg]", "[include mod_data/user.cfg] # note")
                    .replace("[led chamber_light]", "[led  chamber_light] # light"))
                self.base.write_text(self.base.read_text()
                    .replace("[controller_fan driver_fan]", "[controller_fan  driver_fan] # fan"))
                self.emergency()
                root, base = read_config(self.printer), read_config(self.base)
                self.assertEqual({name for name in root if name.startswith("include ")},
                                 {"include printer.base.cfg"})
                self.assertNotIn("led  chamber_light", root)
                self.assertNotIn("controller_fan  driver_fan", base)
                self.assertEqual(base["led chamber_led"]["white_pin"], "PA8")
                self.assertEqual(base["fan_generic pcb_fan"]["pin"], "PB7")
                self.assertEqual(float(root["heater_bed"]["pid_kp"]), 48.21)
                self.sh("source ./init-main.sh; fix_config")
                root, base = read_config(self.printer), read_config(self.base)
                self.assertEqual({name for name in root if name.startswith("include ")},
                                 {"include printer.base.cfg", "include ./mod/config/feather.cfg",
                                  "include ./mod_data/user.cfg"})
                self.assertEqual(root["led chamber_light"]["white_pin"], "PA8")
                self.assertEqual(base["controller_fan driver_fan"]["pin"], "PB7")
                self.assertNotIn("led chamber_led", base)
                self.assertNotIn("fan_generic pcb_fan", base)
                self.assertEqual(float(root["heater_bed"]["pid_kp"]), 48.21)

    def test_normal_stock_modes_keep_the_vendor_screen_bridge(self):
        for mode in ("stock", "stock-soft"):
            with self.subTest(mode=mode):
                self.stock(MODELS[0])
                self.sh('source boot/boot_mode.sh; forge_x_publish_stock_mode "$MODE"; ./S55boot start',
                        MODE=mode)
                self.assertIn("[include ./mod/config/stock.cfg]", self.printer.read_text())

    def test_unavailable_chroot_cannot_add_mod_include_or_block_clean_stock(self):
        self.stock(MODELS[1])
        original = self.printer.read_bytes(), self.base.read_bytes()
        log = self.emergency(CHROOT_FAIL="7")
        self.assertIn("Starting stock firmware anyway", log)
        self.assertEqual((self.printer.read_bytes(), self.base.read_bytes()), original)
