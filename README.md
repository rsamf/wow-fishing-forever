<div align="center">

<img src="/assets/cover-photo.jpg" alt="AI-generated photo of a bot fishing" width="360" />
<h1>WoW Fishing Forever</h1>

<p><strong>A fishing bot for WoW</strong></p>


<p>
  <a href="https://github.com/rsamf/wow-fishing-forever/actions/workflows/ci.yml"><img src="https://github.com/rsamf/wow-fishing-forever/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/rsamf/wow-fishing-forever/blob/main/LICENSE"><img src="https://img.shields.io/github/license/rsamf/wow-fishing-forever.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/endpoint?url=https://gittokens.rsamf.com/badge/rsamf/wow-fishing-forever" alt="tokens" />
</p>

<p>
  <a href="#install"><b>Install</b></a>
  &nbsp;·&nbsp;
  <a href="#go-fish"><b>Go Fish</b></a>
  &nbsp;·&nbsp;
  <a href="#commands"><b>Commands</b></a>
  &nbsp;·&nbsp;
  <a href="#how-it-works"><b>How It Works</b></a>
  &nbsp;·&nbsp;
  <a href="#license"><b>License</b></a>
</p>
</div>

A fishing bot for **World of Warcraft: Forever**, successor to the 2019
[wow-fishing-bot](https://github.com/rsamf/wow-fishing-forever/tree/60d0710), now with many improvements, so you can now fish *forever*. It watches the
game window for the built-in interact icon over your bobber, listens to the game's own splash
sound for the bite, and presses your Interact key.

> [!NOTE]
> 🎉 **Announcement** This was my very first Python project but, surprisingly, my most popular repo on GitHub. 
> When I originally released this for WoW Classic, I had no idea it would get this much attention. I left this
> project unmaintained for 7 years, but I felt it was time for a return when I saw WoW Forever coming. I have 
> come back to make many major improvements to the bot and its accessibility. The original bot was only suited 
> for programmers, but now, I've designed it to be accessible to anyone by releasing GUI executables. Enjoy but 
> understand the risk you're taking!


## Install

### Download an executable (easy, but not recommended)

> [!CAUTION]
> Blizzard uses Warden, an anti-cheat program running alonside World of Warcraft. Warden is known
> to scan for open window titles or process names. They can discover this project and ban "wowfish*".
> Thus, it is recommended that you clone, rename the window title and process, and run the python, itself.

Grab the file for your OS from the
[latest release](https://github.com/rsamf/wow-fishing-forever/releases/latest):

| OS | file |
|---|---|
| Windows 10/11 (x86_64) | `wowfish-<version>-windows-x86_64.exe` |
| macOS (Apple Silicon) | `wowfish-<version>-macos-arm64` |
| Linux (x86_64) | `wowfish-<version>-linux-x86_64` |

The executables are not code-signed, so the first launch needs one extra step:

- **Windows:** SmartScreen shows "Windows protected your PC". Click *More info*, then
  *Run anyway*.
- **macOS:** Gatekeeper blocks it. Run `xattr -d com.apple.quarantine wowfish-*` in Terminal
  once, and `chmod +x wowfish-*` if needed. Intel Macs: use the developer install below.
- **Linux:** `chmod +x wowfish-*`.

Verify downloads against `SHA256SUMS.txt` from the same release.

### Run from source

Clone and run in place:

    git clone https://github.com/rsamf/wow-fishing-forever
    cd wow-fishing-forever
    uv sync --group dev
    uv run wowfish doctor

### Additional steps for Mac users

macOS cannot record one app's sound, and it keeps the screen and the keyboard behind privacy
permissions, so a Mac needs a few one-time steps:

1. **Audio.** Install [BlackHole 2ch](https://existential.audio/blackhole/). In *Audio MIDI
   Setup*, click **+** > *Create Multi-Output Device*, tick your speakers (or headphones) and
   BlackHole 2ch, and choose that device in *System Settings > Sound > Output*, so you still
   hear the game. wowfish listens to BlackHole by itself; to use another device, pick it on the
   Setup tab and click *Use this device* (this sets `audio.device`). Without BlackHole or
   another virtual device the bot does not start: it never falls back to the microphone.
2. **Permissions.** macOS grants them to the app wowfish runs in: Terminal (double-clicking
   `wowfish-gui` opens it in Terminal too), or iTerm and the like. In *System Settings > Privacy
   & Security*, switch that app on under:
   - *Screen & System Audio Recording*, to see the game window. Quit and reopen the app after.
   - *Accessibility*, to press keys in the game.
   - *Microphone*, to listen to BlackHole. macOS asks the first time the bot listens.

   Start shows macOS's prompts for the first two, and `wowfish doctor` says which are missing.
   macOS 15 also asks whether Terminal may "bypass the system private window picker" when the
   bot first looks at the game, and again about once a month; click *Allow*.

macOS support is new: it has been tested on macOS 15 in a virtual machine with a stand-in game
window, not yet in WoW on a real Mac. Please open an issue if it misbehaves.

## Go Fish

> [!CAUTION]
> **Use at your own risk.** Automating gameplay violates Blizzard's terms of service and can
> get your account banned. This project exists for educational purposes only.

In the game:

1. *Options > Gameplay > Controls*: enable **Auto Loot**.
2. *Options > Keybindings > Targeting*: bind **Interact With Target**. wowfish assumes `f`.
3. Put **Fishing** on an action bar key. wowfish assumes `1`.
4. Type `/console SoftTargetIconGameObject 1` once. This shows the gold gear icon over your
   bobber whenever it is close enough to interact with.
5. *Options > Sound*: set **Ambience** and **Music** to 0 and keep **Sound Effects** up.
6. Optional, a lure: make a macro and put it on an action bar key, then set that key as the
   **Lure key** on the Setup tab (or `lure_key` in the config):

       /use Shiny Bauble
       /use 16

   `/use 16` puts the lure on the fishing pole in your main hand. The bot presses the key before
   its first cast and again every `lure_minutes` (default 10), when the buff runs out. If the lure
   is not in your bags, the macro does nothing and fishing carries on.


**Note to Linux users**: On GNOME, the first synthetic key press opens a "Remote Desktop" dialog. Switch on *Allow Remote Interaction* and click *Share*. Until you do, key presses are silently dropped.

**Note to Wayland users**: A game running as a native Wayland client (e.g. Proton with `PROTON_ENABLE_WAYLAND=1`) is supported on Hyprland: install [`grim`](https://gitlab.freedesktop.org/emersion/grim) for screen capture; keys go through the compositor's virtual keyboard. The game must be on screen while fishing. On other compositors (GNOME, KDE), run the game under Xwayland (`PROTON_ENABLE_WAYLAND=0`): native Wayland windows are hidden from other programs there, so only Xwayland windows show up in the window list.

**Note to Windows users**: You may need to run the program in admin mode.

Stand at the water and run the GUI:

    wowfish gui          # or double-click wowfish-gui

Or run it from terminal:

    wowfish doctor                      # checks the compatibility with this machine
    wowfish config                      # creates the config file; edit cast_key / interact_key
    wowfish run                         # measures the icon on its first cast; Ctrl-C stops

Every time you press **Start**, wowfish shows the windows that are open, each with its icon, title and a snapshot, and asks which one is the game. The one titled "World of Warcraft" comes first, but any window works, so a client in another language or with another title is fine. The bot watches that window, presses keys only while it is focused, and (on Linux and Windows) hears only the app that owns it. Nothing about the choice is saved.

In the terminal, `wowfish run` prints the same list with numbers: press Enter for the first window or type a number. A script can answer for you: `echo 1 | wowfish run`.

While the bot is running, keep the water in view and the game client in focus, or turn on background fishing:

### Fishing in the background

Tick **Fish while I use another window** on the Setup tab (`background = true` under `[run]` in the config file) and you can work in other windows while the bot fishes. When it hears the splash it brings the game to the front, presses Interact, waits for the loot, casts again, and gives focus back to the window you were in. That takes a few seconds per fish, and anything you type in that time goes to the game. With the option off, the bot pauses whenever the game is not the focused window.

- In the game, turn on **Sound in Background** (*Options > Audio*), or the bot cannot hear the splash.
- Keep the game window open. It can be covered by other windows, but not minimized.
- If the system refuses to hand the game the focus, the bot presses nothing and waits for you to click into the game.
- **GNOME:** allow the "Remote Desktop" prompt. The bot gets back to a native Wayland app (most browsers and editors) by pressing Alt+Tab, so leave Alt+Tab on its default "switch windows".
- **Hyprland:** a game running as a native Wayland window must also stay uncovered on a visible workspace, because the bot can only read the screen there. A game under Xwayland can be covered.
- **macOS:** the bot brings the game's whole app forward, not one window of it.

To vary the bot's rhythm, fill in the `[behavior]` section of the config file (`wowfish config --path`): breaks after a stretch of fishing, a reaction delay before Interact, the odd bite let go on purpose, uneven key holds, and a jump before the occasional cast. It is all off by default.

To close the game when the time limit runs out, make a macro with `/quit`, put it on an action bar key, and enter that key as the Quit key on the Setup tab (`quit_key` in the config file). Once the session is over, the bot lets the cast in hand finish, presses the key, and waits up to 30 s for the game window to close (away from an inn, logging out takes 20 s). If the window stays, it presses again, three times at most.

### Fishing without the gear icon

By default the bot waits for the gold gear icon over the bobber before it starts listening. Two other modes exist for setups where that icon never shows, or where something better marks the bobber. Both are off unless you turn them on, so the bot behaves exactly as described above until you do. Switch one on for a single run with a flag, or for good in the config file under `[run]`:

    wowfish run --sound-only            # sound_only = true
    wowfish run --column                # bobber_column = true
    wowfish run --column --sound-only   # both; a flag never turns a mode off

**Sound only** (`--sound-only`) skips the gear icon entirely. After each cast the bot gives the bobber a moment to land, then listens for the splash and presses Interact when it hears one. Use it when an addon handles interaction for you or the icon is hidden. Since the bot never sees the bobber, it cannot tell a catch from an empty hook, so every Interact counts as a catch in the stats, and it recasts after `cast_timeout_s` with no splash.

**Column of light** (`--column`) watches for a tall golden beam over the bobber instead of the gear icon, the kind a "node sight" style addon draws. Just before each cast the bot takes a screenshot, then looks for what turned golden afterwards, so gold in your UI is ignored. For this to work:

- Keep the camera still while fishing. Moving it changes the reference shot and the bot stops seeing the beam.
- Keep the water and the beam in view, same as with the gear icon.

Once the beam is up, the bot listens for the splash. It also presses Interact if the beam vanishes while it waits, because the beam drops out as a fish bites, which catches bites whose splash is too quiet to hear. After Interact it checks that the beam is gone; if no beam appears within `icon_timeout_s` of the cast, it recasts. It works with or without `--sound-only`.

Every decision in these modes is written to the log with the cast number and time, so if a run goes wrong, `wowfish --verbose run --column` and the log file from `wowfish doctor` show what the bot saw and heard.

## Commands

| command | what it does |
|---|---|
| `wowfish gui` | The setup and fishing window |
| `wowfish run [--minutes N]` | Ask which window is the game, then fish from the terminal until Ctrl-C or the session limit |
| `wowfish run --sound-only` | Skip the gear icon and act on the splash alone, for this run only |
| `wowfish run --column` | Find the bobber by its column of light (e.g. a "node sight" addon) instead of the gear icon, for this run only |
| `wowfish doctor` | Check OS, display, OpenCV, game audio capture, input, config |
| `wowfish config` | Create the config file if needed and print the resolved settings |
| `wowfish config --path` | Print only the config file location |
| `wowfish --version` | Print the version |

Add `--verbose` before any command for debug logging. `doctor` prints the log file path.

## How It Works

This bot looks at pixels and listens to sound, and it presses the keys to cast and loot. It does not read memory, inject code, inject network traffic, or rely on an addon.

1. **Cast**: It casts using your specified cast key. Each key press is simulated with a `key_hold_ms` timer.
2. **Detect bobber**: WoW draws a gold gear sprite over the bobber when it is in interact
range. If you do not see the gold gear sprite above the bobber, that means the bobber is out of range for the interact key to work, so the bot will recast. The bot will scan for the sprite using template matching from OpenCV, and it matches it against the game window with a masked, mean-subtracted template match. If it doesn't find it, it will recast until it does. The [sound-only and column-of-light modes](#fishing-without-the-gear-icon) replace this step with listening alone, or with a golden beam drawn by an addon.
3. **Detect bite**: WoW plays one of its splash clips when a fish bites. The bot listens only to the process that owns the window you picked (and the processes it started), so music or a video elsewhere does not get in the way. The bot fingerprints the first 0.8 seconds of each as a log-mel spectrogram with the gain removed. If there's a match, the bot will simulate the interact key, and auto-loot should pick up your fish. After all that, the bot recasts.

## License

MIT. See [LICENSE](LICENSE).
