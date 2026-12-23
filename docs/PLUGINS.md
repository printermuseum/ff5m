# Example plugins

Forge-X user packages add configuration, macros, Klipper modules, or Feather Quick Actions without editing shipped files.

| Plugin | What it provides | Download |
| --- | --- | --- |
| Chamber Quick | Declarative Feather menu: chamber readings, manual keypad, ±5 °C steps, material presets and OFF. Passive sensor support; heating locked by default (OFF remains available). | **GitHub ZIP attachment: pending upload.** |

To install a package, extract its folder under `mod_data/plugins/` in Fluidd/Mainsail (SSH: `/opt/config/mod_data/plugins/`), follow its own README, and reboot the printer. The Chamber Quick ZIP contains only `config.cfg`, `quick.cfg` and `README.md`. Make settings changes in its own `config.cfg`; it defines five variables in the existing `[gcode_macro _CLIENT_VARIABLE]` section and adds no Python or G-code macros. The heating limit (`variable_cq_max`) defaults to zero (OFF remains available); only enable heating after verifying the hardware and approved maximum for your own installation. The presets are examples for specific filament products, not general temperature recommendations.

See [Quick Actions](QUICK.md) to create a Feather menu and [Extending Forge-X](EXTENDING.md#your-own-klipper-packages) for package layout, removal and rollback.
