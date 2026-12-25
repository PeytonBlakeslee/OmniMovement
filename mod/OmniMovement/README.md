# OmniMovement 2.6.1

Sprint in any direction in Borderlands 2 and Borderlands: The Pre-Sequel, keep sprinting while you shoot, and tune how sprinting feels.

## Install

You need the [Willow2 Mod Manager](https://bl-sdk.github.io/willow2-mod-db/) for your game.

1. Close the game.
2. If you have an older version, delete the `OmniMovement` folder and `OmniMovement.sdkmod` from `sdk_mods`, whichever you have. Your settings are stored separately and are kept.
3. Download **one** of these from the [Releases page](https://github.com/PeytonBlakeslee/OmniMovement/releases). Both contain the same mod:
   - **`OmniMovement.sdkmod`** (recommended): put the file in the game's `sdk_mods` folder. Do not unzip it.
   - **ZIP**, the folder version: extract it into `sdk_mods`, so that `sdk_mods/OmniMovement/__init__.py` exists.
4. Start the game and open the Mods menu. Enable OmniMovement if it isn't already.

Do not install both: the game would only load the folder. Versions before 2.6.0 only come as a ZIP. GitHub's own "Source code" downloads can't be installed.

To uninstall, close the game and delete `OmniMovement.sdkmod` or the `OmniMovement` folder from `sdk_mods`. The mod never changes game files on disk.

## How it plays

- Sprint works forwards, sideways and backwards.
- Your Sprint button switches between walking and sprinting, and the mod remembers which one you chose. When crouching, aiming or a skill interrupts your sprint, it comes back by itself.
- Shooting from the hip no longer stops your sprint.

## Settings

Every change applies right away.

| Setting | Default | What it does |
| --- | --- | --- |
| Omnidirectional Sprint | On | Sprint in any direction. |
| Sprint Assist | On | The Sprint button switches between walking and sprinting, and sprint resumes after interruptions. |
| Starting Mode | Sprint | Whether you start out sprinting or walking. |
| Direction Changes | Vanilla | Vanilla keeps the game's momentum. Responsive turns faster. Near-instant turns almost at once. Borderlands 2 only. |
| Center Gap Window (ms) | 50 | How long sprint survives without input, such as a stick crossing its center or the gap between two keys. |
| Coyote Time | On | You can still jump just after running off a ledge. Borderlands 2 only. |
| Coyote Time Window (ms) | 200 | How long after the ledge you can still jump. Borderlands 2 only. |
| Sprint While Hip-Firing | On | Shooting from the hip does not stop your sprint. |
| Begin Sprint While Firing | On | You can also start sprinting while shooting. Needs Sprint While Hip-Firing. |
| Crosshair While Sprinting | On | Keep the weapon's crosshair on screen. |
| Walking Accuracy While Sprinting | On | Shots are as accurate as when walking. In The Pre-Sequel this applies from your next sprint. |
| Precision Sprint | On | Tilting the stick part of the way sprints more slowly. Full tilt is unchanged, and so is the keyboard. |
| Precision Strength (%) | 70 | How much slower a partial tilt is. |

## Good to know

- **Co-op is untested.** As a guest you keep the game's normal jumping, because Coyote Time needs the host's authority.
- **Sprint Set-and-Forget** also controls sprinting. The mod writes a note in the log if both are active; use one of them.
- **Begin Sprint While Firing in Borderlands 2** relies on a change to the running game that the mod checks first. If your game version does not match, the mod says so in the log and only keeps an existing sprint going.
- Proton and Wine are untested.

## If something goes wrong

- **Movement or a weapon looks stuck:** turn OmniMovement off and on again in the Mods menu.
- **The log says a restore failed and to restart the game:** close the game fully before playing on.
- **Anything else:** [Report it](https://github.com/PeytonBlakeslee/OmniMovement/issues) with the game, what you did, whether you were alone or in co-op, and the matching lines from `Binaries/Win32/Plugins/unrealsdk.log`. Remove personal names and paths first.
