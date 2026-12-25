![OmniMovement](assets/banner.svg)

[![Latest release](https://img.shields.io/github/v/release/PeytonBlakeslee/OmniMovement?label=release)](https://github.com/PeytonBlakeslee/OmniMovement/releases/latest) ![Games: Borderlands 2 and The Pre-Sequel](https://img.shields.io/badge/games-BL2%20%7C%20TPS-orange) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Sprint in any direction in Borderlands 2 and Borderlands: The Pre-Sequel, keep sprinting while you shoot, and tune how sprinting feels.

**[Download](https://github.com/PeytonBlakeslee/OmniMovement/releases/latest)** · [Installation](#installation) · [User guide](mod/OmniMovement/README.md) · [Report a problem](https://github.com/PeytonBlakeslee/OmniMovement/issues)

## Features

- Sprint forwards, sideways and backwards.
- The Sprint button switches between walking and sprinting, and sprint comes back after interruptions.
- Keep sprinting, or start sprinting, while you shoot from the hip.
- Keep the crosshair and walking accuracy while sprinting.
- Sprint more slowly by tilting the stick part of the way.
- Borderlands 2 only: faster direction changes, and a jump just after running off a ledge.

## Installation

You need the [Willow2 Mod Manager](https://bl-sdk.github.io/willow2-mod-db/) for your game.

1. Close the game.
2. If you have an older version, delete the `OmniMovement` folder and `OmniMovement.sdkmod` from `sdk_mods`, whichever you have. Your settings are stored separately and are kept.
3. Download **one** of these from the [Releases page](https://github.com/PeytonBlakeslee/OmniMovement/releases). Both contain the same mod:
   - **`OmniMovement.sdkmod`** (recommended): put the file in the game's `sdk_mods` folder. Do not unzip it.
   - **ZIP**, the folder version: extract it into `sdk_mods`, so that `sdk_mods/OmniMovement/__init__.py` exists.
4. Start the game and open the Mods menu. Enable OmniMovement if it isn't already.

Do not install both: the game would only load the folder. Versions before 2.6.0 only come as a ZIP. GitHub's own "Source code" downloads can't be installed.

## Main settings

| Setting | Default | What it does |
| --- | --- | --- |
| Omnidirectional Sprint | On | Sprint in any direction. |
| Sprint Assist | On | The Sprint button switches between walking and sprinting. |
| Sprint While Hip-Firing | On | Shooting from the hip does not stop your sprint. |
| Crosshair While Sprinting | On | Keeps the weapon's crosshair on screen. |
| Precision Sprint | On | Tilting the stick part of the way sprints more slowly. |
| Direction Changes | Vanilla | How quickly you turn around. Borderlands 2 only. |
| Coyote Time | On | You can still jump just after running off a ledge. Borderlands 2 only. |

The [user guide](mod/OmniMovement/README.md) explains every setting and what to do when something goes wrong.

## Compatibility

Borderlands 2 and Borderlands: The Pre-Sequel on Windows, in single player. Co-op is untested. As a guest you keep the game's normal jumping, because Coyote Time needs the host's authority. Do not use it together with Sprint Set-and-Forget, which also controls sprinting. Proton and Wine are untested.

## More

[User guide](mod/OmniMovement/README.md) · [Changelog](CHANGELOG.md) · [Report a problem](https://github.com/PeytonBlakeslee/OmniMovement/issues) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

This is an unofficial mod, not affiliated with Gearbox or 2K.

<details>
<summary>Other mods for Borderlands 2 and The Pre-Sequel</summary>

- [Auto Pickup](https://github.com/PeytonBlakeslee/AutoPickup)
- [Controller Deadzone Control](https://github.com/PeytonBlakeslee/ControllerDeadzone)
- [Controller Manager](https://github.com/PeytonBlakeslee/ControllerManager)
- [Loot Recovery](https://github.com/PeytonBlakeslee/LootRecovery)
- [No Warp Tunnel](https://github.com/PeytonBlakeslee/NoWarpTunnel)

</details>