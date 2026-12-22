# Customizing and extending Forge-X

You can add your own macros, change almost any Forge-X or Klipper setting, show your own dialogs on the Feather screen, add your own Klipper modules, run your own programs, and start your own services. None of this requires editing Forge-X's own files, which are replaced when you update.

**Jump to:**
[Where your changes are stored](#where-your-changes-are-stored) ·
[Add or override settings and macros (`user.cfg`)](#add-or-override-settings-and-macros-usercfg) ·
[Quick Actions on Home and Print](#quick-actions-on-home-and-print) ·
[Your own dialogs on the Feather screen](#your-own-dialogs-on-the-feather-screen) ·
[Your own Klipper packages](#your-own-klipper-packages) ·
[Run your own programs from G-code](#run-your-own-programs-from-g-code) ·
[Your own startup services](#your-own-startup-services) ·
[Moonraker settings](#moonraker-settings) ·
[Other options](#other-options)

> [!WARNING]
> Custom macros and services run as `root` and can move the printer, heat it, or use up memory. Test them while the printer is idle, and keep the printer's 128 MiB of RAM in mind. If a change stops Klipper from starting, remove it from `user.cfg` or boot through the [Dual Boot recovery menu](DUAL_BOOT.md).

## Where your changes are stored

| What | Where | When it is applied |
| --- | --- | --- |
| Klipper settings and macros | `mod_data/user.cfg` (Fluidd/Mainsail: **Configuration → mod_data**) | After a Klipper restart |
| Your own Klipper packages (Python modules) | `mod_data/plugins/<package>/` | After a printer reboot |
| Moonraker settings | `mod_data/user.moonraker.conf` | After a Moonraker restart |
| Startup services | `/data/.mod/.forge-x/etc/init.d/S*` (over SSH) | At boot |

The normal `RESTART`, `SAVE_CONFIG`, and `FIRMWARE_RESTART` commands work with every screen, including Stock (see [Klipper restart and saving](SCREEN.md#klipper-restart-and-saving)).

Files in `mod_data` are kept when you update Forge-X. Make a copy with `TAR_BACKUP` before uninstalling (see [Backup Management](CONFIGURATION.md#backup-management)).

## Add or override settings and macros (`user.cfg`)

`user.cfg` is loaded after the Forge-X configuration and the optional `tune_config` settings. Forge-X adds a generated `plugins.cfg` include at the end of `user.cfg`, so user plugin package configuration can override settings defined earlier in that file. Klipper merges sections that appear more than once:

- an option you write in `user.cfg` replaces the earlier value of the same option;
- options you do not write keep their original values;
- a section that does not exist yet is simply added.

This works for any Klipper section, including macros that come with Forge-X. The Forge-X macros are in [`macros/base.cfg`](../macros/base.cfg) and the other files in [`macros/`](../macros/); you can also find them in Fluidd under **Configuration → mod**.

**Create your own macro:**

```ini
[gcode_macro MY_CUSTOM_MACRO]
description: My custom macro
gcode:
  M117 Hello, World!
```

**Change a setting of an existing Forge-X section** (only the listed option changes):

```ini
[gcode_macro _KAMP_Settings]
variable_purge_amount: 60

[temperature_sensor weightValue]
trigger_value: 700
```

**Replace a Forge-X macro:** write a section with the same name and your own `gcode:`. This replaces the whole macro, including its safety checks and anything other Forge-X macros expect from it. Macros whose names start with `_` are internal and may change between Forge-X versions, so check your overrides after each update.

For material presets, see [Material slots](CONFIGURATION.md#material-slots). For the list of Forge-X settings, see [Configuration](CONFIGURATION.md).

## Quick Actions on Home and Print

Tap **QUICK** next to the temperature cards on Home or the job metrics on Print.
The defaults are **LIGHT**, **AIR** (AD5M Pro only), and **POWER**. LIGHT, AIR,
and your own actions are available during a print or pause by default. POWER is
only available from Home while idle and asks for confirmation.

Both buttons are enabled by default. **Settings → Interface options** has
independent **Quick Actions on Home** (`feather_quick_on_home`) and **Quick Actions
on Print** (`feather_quick_on_print`) switches. Disabling either button restores
that screen's full original layout without changing the other one.

To add actions after the defaults, edit `mod_data/user.cfg` and restart
Klipper. Replace the example commands with macros or G-code commands
available on your printer.

```ini
[feather_screen]
quick_actions_append:
  command "STATUS": STATUS
  command "PARK HEAD"
    during_print: no
    gcode: PARK_HEAD
  end
  toggle "CASE FILTER"
    during_print: always
    state: { printer["output_pin case_filter"].value > 0 }
    on: FILTER_ON
    off: FILTER_OFF
  end
  label "BED": { '%.1f' | format(printer.heater_bed.temperature) } C
  menu "PRINTER INFO"
    during_print: yes
    command "POSITION": GET_POSITION
    command "MATERIAL": MY_MATERIAL_DIALOG
  end
```

- **`command`** runs a command. Its arguments can use Klipper-style
  `{ expression }` templates. Use the block with `gcode:` to set options; the
  single-line form still works. Set `keep_open: yes` to leave Quick Actions
  open after pressing the button (the default is `no`). A macro can also
  [open a Feather dialog](#your-own-dialogs-on-the-feather-screen).
- **`toggle`** runs `on` when `state` is false and `off` when it is true.
  Use a boolean or 0/1 from Klipper. If the state is unavailable, the
  button is disabled. Toggles keep Quick Actions open by default; set
  `keep_open: no` to close it when the toggle is pressed.
- **`label`** displays a read-only text line with a live value. It refreshes
  once per second while the menu is open and tapping it has no effect. The
  displayed text is repainted when its value changes. Use the single-line
  form above or a block with `value:` and optional `during_print:`.
- **`menu`** groups actions. Tap **BACK** to go up one level.
- Close each command, toggle, label or menu block with `end`.

The quoted names in `command`, `toggle`, `label`, and `menu` declarations can also use
`{ expression }` templates to display current printer status. Use single
quotes inside the name for object names or strings. The rendered name must
fit within 24 printable characters. Unavailable or invalid values display
`?` in place of expressions until the name can be rendered again.
For `label`, the 24-character limit includes the name and value together.
Use the `format` filter to control the number of decimal places in a reading.

For example, show a live counter only while a print is active:

```ini
label "COUNT"
  during_print: yes
  value: { printer["gcode_macro MY_COUNTER"].count }
end
```

For example, to increment a macro's counter and keep its current value visible:

```ini
command "COUNT: { printer['gcode_macro MY_COUNTER'].count }"
  keep_open: yes
  gcode: MY_COUNTER COUNT={ printer["gcode_macro MY_COUNTER"].count + 1 }
end
```

Use `enabled_if:` on a command, toggle or number to keep it visible but
unavailable while a condition is false or unknown. An optional short
`disabled_hint:` explains why. A queued action checks the condition again
before sending G-code. Keep safety checks in the macro itself.

```ini
[feather_quick filament.tools]
items:
  command "UNLOAD"
    enabled_if: { printer.extruder.can_extrude }
    disabled_hint: HEAT NOZZLE FIRST
    gcode: MY_UNLOAD
  end
  number "FEED LENGTH"
    min: 1
    max: 100
    initial: 10
    gcode: MY_FEED MM={value}
  end
  number "LIVE Z"
    type: float
    decimals: 2
    min: -1
    max: 1
    initial: { printer["gcode_macro LIVE_Z"].offset | round(2) }
    gcode: MY_OFFSET Z={value}
    keep_open: yes
  end
```

`number` opens the standard numeric keypad. Its type defaults to `int`.
Use `type: float` for decimals; optional `decimals` limits fractional digits
(0–8). The keypad accepts up to 14 characters including sign and decimal point.
Bounds are optional. The initial value, literal or template, must fit
the configured range and precision. If omitted it is zero, or the nearest
bound if zero is outside the range. Telemetry does not change an open draft.
CANCEL returns to the same menu page without sending anything; OK passes the
validated number as `value` to the action's G-code template.

Set `during_print: yes` for printing and paused only, `during_print: no` for
idle only, or `during_print: always` for both (the default). While a job is still
preparing, only `always` is available. Children must also satisfy the rules on
their parents. If a job changes while a menu is open, it returns to the nearest
available parent.

If Klipper is busy, your command or toggle is accepted into its normal queue
and Feather shows **PRINTER BUSY. ACTION QUEUED UNTIL COMMANDS FINISH**. You can
still open or close menus. The action is unavailable immediately, and **PENDING**
appears only if it is still waiting or running after 500 ms. Feather checks
availability again before letting a queued action run. Successful commands show
**ACTION COMPLETE**, unless they open a dialog. POWER never enters the queue.

Only add commands you intend to run during an active job. QUICK does not
change Klipper's command safety checks. Legacy lists keep their eight-entry root and five-shortcut submenu limits.
Block syntax supports 128 nonblank lines per contribution and three submenu levels.
Long menus get **PREV** and **NEXT** buttons.

### Group buttons and readings

Use `row ... end` to keep one to three items side by side or `wrap ... end`
for equal-size controls that spill onto the next line. Each block starts a
new row. Four short buttons fit across the standard 800×480 screen; a fifth
starts the next line. Longer captions get wider cells. Templated captions and toggle
states reserve room so the buttons do not move as their values change. In a fixed
row a long caption or readout uses two lines rather than losing its ending.
Mix as many sibling rows and wraps as needed at the root or inside
a menu. Don't nest layout blocks directly inside other layout blocks.
On its own line between menu items or layout blocks, `separator` draws a thin,
non-interactive rule with extra space on both sides. Consecutive rules collapse; a rule is not drawn at the
top or bottom of a page. A label in either block occupies its own cell and never receives taps.
Without layout blocks the existing compact root grid and submenu list stay
unchanged. In a custom layout, ungrouped items use a full row.

### Add a plugin menu without replacing user actions

Put macros in the package's usual `config.cfg`. Beside it, add a `quick.cfg`
with one or more named sections. Only Feather reads this sidecar, and only
for packages whose `config.cfg` the overlay selected. An empty `config.cfg`
is enough for a menu-only package. Don't include `quick.cfg` manually.
Use a regular UTF-8 INI file without a byte-order mark. Feather never follows
symlinks or includes in a sidecar. A file it cannot read or parse is skipped;
inside a readable file, only the invalid section is skipped. See the Klipper
log for its path, group, and error. The first valid group with a given ID wins.
Invalid `quick_actions` falls back to the defaults; invalid `quick_actions_append`
is skipped without replacing a valid root menu.
Older versions ignore the sidecar. Inactive Feather, Stock, Guppy and
Headless do not need a `[feather_screen]` section in the package.

```ini
[feather_quick chamber.heater]
when: { 'heater_generic chamber' in printer }
items:
  menu "CHAMBER { printer['heater_generic chamber'].temperature | int }/{ printer['heater_generic chamber'].target | int } C"
    wrap
      command "SET 50C"
        keep_open: yes
        gcode: CHAMBER_SET T=50
      end
      command "SET 60C"
        keep_open: yes
        gcode: CHAMBER_SET T=60
      end
      command "SET 80C"
        keep_open: yes
        gcode: CHAMBER_SET T=80
      end
    end
    separator
    row
      command "SET +5C"
        keep_open: yes
        gcode: CHAMBER_STEP D=5
      end
      command "SET -5C"
        keep_open: yes
        gcode: CHAMBER_STEP D=-5
      end
    end
    separator
    command "TURN OFF": CHAMBER_SET T=0
  end

[feather_quick chamber.sensor]
when: { 'heater_generic chamber' not in printer and 'temperature_sensor chamber' in printer }
items:
  label "CHAMBER": { printer['temperature_sensor chamber'].temperature | round(1) } C
```

The example expects the plugin to supply its own `CHAMBER_SET` and
`CHAMBER_STEP` macros for the printer's hardware and temperature limits.
Use distinct IDs (such as `chamber.heater`); groups follow built-in and user
entries in ID order. Omit `when` for an unconditional group. When the
expression is false or unavailable, the whole group stays hidden. Visible
values refresh on Feather's existing screen tick, only while QUICK is open.
You can also put named sections directly in `user.cfg` on firmware
supporting this format. Sidecars contain only named sections, not macros or includes.

## Your own dialogs on the Feather screen

Feather shows standard Klipper action prompts (the same `action:prompt_*` messages that Fluidd and Mainsail use) as a modal dialog. A macro sends the messages with `RESPOND`, one message per line:

| Message | What it does |
| --- | --- |
| `action:prompt_begin <title>` | Starts a dialog with this title. |
| `action:prompt_text <text>` | Adds a line of text. Text wraps, and longer dialogs have page controls. |
| `action:prompt_button <label>\|<G-code>\|<color>` | Adds a button on its own row. |
| `action:prompt_button_group_start` / `action:prompt_button_group_end` | Puts the buttons between them on one row. |
| `action:prompt_footer_button <label>\|<G-code>\|<color>` | Adds a button to the bottom row. |
| `action:prompt_show` | Shows the dialog. |
| `action:prompt_end` | Closes the dialog. |

Buttons:

- The G-code after the first `|` runs when the button is pressed. If you leave it out, the label is used as the G-code. The G-code itself cannot contain `|`.
- The color is optional: `error`, `warning`, or `secondary` give the button a different style. Anything else, or no color, gives a normal button.
- Pressing a button does **not** close the dialog. Close it with `RESPOND TYPE=command MSG=action:prompt_end` in the button's G-code, or by calling a macro that does this.
- Button labels and rows wrap when needed. Longer dialogs have page controls; large footer groups can continue in the paged body.
- The titles `Resurrection` and `Previous timelapse` are used by Forge-X's own dialogs. Do not use them for your dialogs.

**Example: a menu for choosing a lane layout** (this is the kind of dialog one user built to control a multi-material unit):

```ini
[gcode_macro LANE_LAYOUT_MENU]
description: Ask which lane layout to use
gcode:
  RESPOND TYPE=command MSG="action:prompt_begin Lane Layouts"
  RESPOND TYPE=command MSG="action:prompt_text Choose your desired lane layout for this session:"
  RESPOND TYPE=command MSG="action:prompt_button Standard Mix (PLA/PETG/ABS/TPU)|SET_LANE_LAYOUT LAYOUT=standard"
  RESPOND TYPE=command MSG="action:prompt_button 2x PETG / 2x ABS|SET_LANE_LAYOUT LAYOUT=petg_abs"
  RESPOND TYPE=command MSG="action:prompt_button 2x PLA / 2x ABS|SET_LANE_LAYOUT LAYOUT=pla_abs"
  RESPOND TYPE=command MSG="action:prompt_footer_button Cancel|RESPOND TYPE=command MSG=action:prompt_end|secondary"
  RESPOND TYPE=command MSG="action:prompt_show"

[gcode_macro SET_LANE_LAYOUT]
description: Apply the chosen lane layout
gcode:
  {% set layout = params.LAYOUT|default("standard") %}
  RESPOND TYPE=command MSG="action:prompt_end"
  RESPOND MSG="Lane layout: {layout}"
  # Put your own G-code here, for example SET_GCODE_VARIABLE or a call to your MMU macros.
```

Run `LANE_LAYOUT_MENU` from the Fluidd/Mainsail console, from a macro button, or from another macro such as your own start G-code. Forge-X uses the same mechanism for its own dialogs (filament change, USB preparation, uninstall confirmation), so [`macros/base.cfg`](../macros/base.cfg) has more examples.

A script started with `RUN_SHELL_COMMAND` can also show a dialog. Set `linewise: True` for the command (see the next section) and have the script print the lines starting with `// `, for example `// action:prompt_begin My title`.

## Your own Klipper packages

Since Forge-X 1.4.2 you can add your own Klipper Python modules (extras), for example a driver for extra hardware or a plugin from another project, and even replace stock Klipper modules. Each package is a folder in `mod_data/plugins/` (Fluidd/Mainsail: **Configuration → mod_data**; over SSH: `/opt/config/mod_data/plugins/`). Forge-X links it into Klipper at boot, and it survives Forge-X updates.

A package can contain any of these parts:

```text
mod_data/plugins/
└── hello/                    # one folder per package
    ├── config.cfg            # Klipper configuration for the package (optional)
    ├── plugins/
    │   └── hello_world.py    # new Klipper modules, loaded like files in klippy/extras/
    └── patches/
        └── extras/fan.py     # replacements for existing Klipper modules (advanced)
```

**Example: a minimal package with a new G-code command.**

`mod_data/plugins/hello/plugins/hello_world.py`:

```python
class HelloWorld:
    def __init__(self, config):
        self.message = config.get('message', 'Hello!')
        gcode = config.get_printer().lookup_object('gcode')
        gcode.register_command('HELLO_WORLD', self.cmd_HELLO_WORLD,
                               desc="Print a greeting")

    def cmd_HELLO_WORLD(self, gcmd):
        gcmd.respond_info(self.message)

def load_config(config):
    return HelloWorld(config)
```

`mod_data/plugins/hello/config.cfg`:

```ini
[hello_world]
message: Hello from my package
```

Reboot the printer, then run `HELLO_WORLD` in the console.

How it works:

- **Apply changes with a reboot.** After adding, changing, or removing a package, reboot the printer while it is idle. A Klipper `RESTART` is not enough, because it does not relink the Python files.
- **Keep the package's configuration in its `config.cfg`**, not in `user.cfg`. Then disabling the package also removes its configuration, and Klipper does not fail on a section whose module is gone. `config.cfg` may include other files from the same folder, for example `[include settings.cfg]`.
- **Disable a package** by creating an empty file named `disabled` in its folder and rebooting. Delete the file and reboot to enable it again.
- **`patches/`** follows the paths inside `klippy/`, for example `extras/fan.py` or `toolhead.py`. The original file is kept and restored when you remove the patch. Forge-X's own patches are protected: replacing them needs the experimental `user_plugins_override_patches` option.
- **Conflicts.** If a package has invalid paths, or tries to replace a Forge-X module or a file that another package already replaces, Forge-X skips the whole package and writes an error to `mod_data/log/init.log`. Other packages still load.
- **Errors in your own code** can still stop Klipper from starting. Disable the package (or delete it) and reboot; if the printer is not reachable, use the [Dual Boot recovery menu](DUAL_BOOT.md).
- **Files copied with their original timestamps** (`cp -p`, `rsync -t`, archive extraction) can make Python keep using the old cached code if the size did not change. Run `touch` on the file or delete the `__pycache__` folder next to it, then reboot.
- `mod_data/plugins.cfg` is generated by Forge-X; do not edit it. `TAR_BACKUP` includes your packages.
- Before downgrading to a Forge-X version older than 1.4.2, disable packages that contain `patches/` and reboot once, so the original Klipper files are back in place.

The full rules (naming, ordering between packages, uninstall behavior) are in [User Klipper plugins](../openwiki/workflows/user-klipper-plugins.md).

## Run your own programs from G-code

Define a shell command in `user.cfg`, then run it from any macro or from the console:

```ini
[gcode_shell_command my_script]
command: /opt/config/mod_data/my_script.sh
timeout: 10
verbose: True
```

```gcode
RUN_SHELL_COMMAND CMD=my_script PARAMS="first second"
```

Options:

| Option | Meaning |
| --- | --- |
| `command` | Program to run. |
| `timeout` | Seconds to wait before the process is stopped (default 2). |
| `verbose` | Print the program's output in the console. |
| `mode` | `sync` (default, Klipper waits for the program), `background`, `stream`, `queue`, or `daemon`. The other modes do not block Klipper. |
| `linewise` | Send each output line as a separate message. Needed when the script prints `action:` messages. |
| `debug` | Print extra information about each run. |

A synchronous command exposes its exit code as `printer['gcode_shell_command my_script'].returncode`. It is `None` before completion or after a timeout.

Put scripts in `mod_data` so they survive updates. Make them executable with `chmod +x`.

## Your own startup services

Forge-X starts every script named `S<number><name>` from `/etc/init.d` inside the Forge-X environment (the chroot) after its own services, and stops them in reverse order. The path over SSH is `/data/.mod/.forge-x/etc/init.d/`.

```sh
#!/bin/sh
# /data/.mod/.forge-x/etc/init.d/S90my_service
case "$1" in
  start) /opt/bin/my-daemon & ;;
  stop)  killall my-daemon ;;
esac
```

Make the script executable (`chmod +x`). The scripts are not stored in `mod_data`, so uninstalling Forge-X can remove them. Keep a copy elsewhere.

To use your own Moonraker-compatible server, [install it as a startup service](../openwiki/workflows/chroot-and-web-runtime.md#providing-your-own-api-server), select **Network & Services → Moonraker API → USER_DEFINED**, and restart the printer. Forge-X will update the camera and screen entries through your server. Select **DISABLED** to skip these updates. User startup scripts still run in every mode.

## Moonraker settings

Add your own Moonraker configuration to `mod_data/user.moonraker.conf`, for example:

```cfg
[authorization]
force_logins: true

[notifier my_notifier]
url: http://example.com/notify
events: complete
body: Print finished
```

Restart Moonraker or the printer afterwards. See the [Moonraker documentation](https://moonraker.readthedocs.io/en/latest/configuration/) for all options.

### Spoolman

Forge-X includes Moonraker's [Spoolman](https://github.com/Donkie/Spoolman) component, but the shipped configuration does not enable it. Spoolman itself runs on another computer on your network, not on the printer. To connect Moonraker to it, add this to `mod_data/user.moonraker.conf`, replace `<spoolman-host>` with that computer's address, and restart Moonraker:

```cfg
[spoolman]
server: http://<spoolman-host>:7912
sync_rate: 5
```

Moonraker then reports filament use for the active spool to Spoolman while a print runs, and Fluidd and Mainsail show their spool selector. Like any extra Moonraker feature it uses memory; see the [FAQ](FAQ.md).

To set or clear the active spool from G-code, Moonraker provides the `spoolman_set_active_spool` remote method. Its documentation shows the usual `SET_ACTIVE_SPOOL ID=<id>` and `CLEAR_ACTIVE_SPOOL` macros to add to `mod_data/user.cfg`. These commands can also be used from a Feather dialog; see [Your own dialogs on the Feather screen](#your-own-dialogs-on-the-feather-screen).

See the Moonraker documentation for the [Spoolman options](https://moonraker.readthedocs.io/en/latest/configuration/#spoolman) and [setting the active spool from Klipper](https://moonraker.readthedocs.io/en/latest/configuration/#setting-the-active-spool-from-klipper).

## Other options

- **Linux packages:** install more software with the Entware package manager.
- **Your own screen:** switch to `HEADLESS` mode and run your own display process, or draw with [Typer](TYPER.md). See [Screen Configuration](SCREEN.md).
- **Third-party tools:** HelixScreen is available from its own project. KlipperScreen and Obico may also work. Check memory use with the `MEM` macro first, because they use a lot of RAM.
- **Changing Forge-X itself:** the source is open. See [Contributing](../CONTRIBUTING.md) and [Forge-X Klipper extensions](../openwiki/workflows/klipper-extensions.md).
