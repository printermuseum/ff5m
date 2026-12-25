# Plugins

| Plugin | What it does | Download |
| --- | --- | --- |
| Chamber Quick | See the chamber temperature in Feather’s Quick menu, even with a sensor alone. With a chamber heater, you can also see the target, set it manually or from a material preset, adjust it in 5 °C steps, or turn heating off. | ZIP attachment pending upload. |

## Install a plugin

1. Download the ZIP and unzip it on your computer.
2. In Fluidd or Mainsail, open **Configuration → mod_data → plugins** and copy the extracted plugin folder there.
3. Follow the setup instructions in the plugin’s README, then run `APPLY_PLUGINS` in the console while the printer is idle. It refreshes the plugin links and restarts Klipper, not the whole printer. Wait for Klipper to reconnect. If the plugin also changes Moonraker configuration, restart Moonraker separately as directed by its README.

See [Quick Actions](QUICK.md) to customize a menu or [Extending Forge-X](EXTENDING.md#your-own-klipper-packages) to disable or remove a plugin.
