# Changelog

## 2.6.1

In Borderlands 2, closing Pause on foot restores Coyote Time for the next ledge. Another player's sprint ending no longer resets your Precision Sprint speed.

## 2.6.0

Changes since 1.2.0.

One package for Borderlands 2 and The Pre-Sequel. Your settings are kept.

### Install
- Available as a single `OmniMovement.sdkmod` file, or as a ZIP with the mod's folder. Use only one. **Delete the old `sdk_mods/OmniMovement` folder first**, or the game may keep loading the old version.

### New
- The Pre-Sequel is supported: sprinting in any direction, Sprint Assist, sprinting while firing, crosshair, walking accuracy and Precision Sprint. Direction Changes and Coyote Time are Borderlands 2 only.

### Fixed
- Turning Walking Accuracy While Sprinting on during a sprint left you walking until you pressed Sprint again.

### Changed
- Much less work while sprinting. During an uninterrupted sprint, Borderlands 2 no longer asks the mod anything per frame.
- Begin Sprint While Firing applies at once, instead of after turning the mod off and on.
- Center Gap Window now defaults to 50 ms instead of 100. A value you have already saved is kept.
- The mod writes its settings to the log when it is enabled, for bug reports.

### Removed
- The experimental C++ backend and its Movement Backend option.

## 1.2.0

See the [release notes](https://github.com/PeytonBlakeslee/OmniMovement/releases/tag/v1.2.0).
