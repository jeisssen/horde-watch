# Horde Watch

A Windows tray app that tells you the moment Horde character creation opens on US PvP in
WoW: Forever. You get a Windows notification and the Horde horn at a volume you pick, and it can
also press the game's **Finish** button for you.

Blizzard publishes no lock status, so the app reads the free status feed from
[Horde Open](https://hordeopen.com), which combines player reports. An alert is only as
fast as the first person who reports an opening there.

> **Heads up:** the auto-click feature controls your game with simulated mouse clicks.
> Blizzard's rules don't allow automation, so using it is at your own risk to your account.

## Install

1. Download **HordeWatch.exe** from the [Releases](../../releases) page.
2. Put it in its own folder (for example `C:\Users\<you>\HordeWatch`) and double-click it.
   Windows may warn that it's from an unknown publisher: click **More info**, then **Run anyway**.
3. The red Horde emblem appears in the system tray (the **^** arrow by the clock; drag it onto
   the taskbar to keep it visible). A green dot means Horde is **open**, yellow means **maybe open**.

Right-click the icon for everything:

| Menu item | What it does |
| --- | --- |
| Horn volume | Off / 25% / 50% / 75% / 100%, plus **Play horn now** to hear it |
| Also alert on "maybe open" | Notification + horn for unconfirmed reports too (they are frequent) |
| Test alert | Shows the notification and plays the horn, so you know what to expect |
| Auto-click... | See below |
| Open log | What it saw and did, with times |

Make sure Windows notifications are on for it: **Settings > System > Notifications**.

## Why does Windows warn me?

Windows SmartScreen shows **"Windows protected your PC"** for any program that isn't signed
with a paid code-signing certificate and hasn't been downloaded by many people yet. It is not
a virus detection. Microsoft Defender's scan finds nothing in HordeWatch.exe.

To check it yourself:

- **Compare the checksum.** In PowerShell, run `Get-FileHash .\HordeWatch.exe` and compare it
  with the SHA-256 listed on the release page. If they match, the file is exactly what was published.
- **Scan it.** Right-click the exe and choose **Scan with Microsoft Defender**, or upload it to
  [VirusTotal](https://www.virustotal.com).
- **Read the code.** Everything is in this repo. You can also build the exe yourself (see below).

Some antivirus programs flag apps like this because of the auto-click feature, which moves the
mouse and presses keys, and because of how PyInstaller packs Python apps into one exe.

## Auto-click setup

Run WoW in **Windowed** or **Windowed (Fullscreen)** mode, go to the character creation
screen, then right-click the tray icon:

1. **Set Finish button position**: hover your mouse over the game's Finish button and hold
   still. A ring counts down from 5, and a green target shows where it was saved.
2. **Set Okay button position**: press Finish once yourself so the
   *"This faction is currently unavailable..."* box shows, then hover over its **Okay**
   button and save the same way.
3. **Test positions**: shows the saved spots on screen, then presses Finish and Okay once.
   If the error box pops up and closes, you're set.
4. Turn on one of:
   - **Auto-click Finish when open or maybe**: presses Finish when the status says open
     or maybe, then retries every 30 s.
   - **Keep pressing Finish every 30-40 s**: presses Finish and then Okay every 30-40 seconds,
     whatever the status says. The first press comes 5 seconds after you switch it on.

Both modes stop by themselves once the creation screen is gone (character made). They stay on
through restarts until you switch them off.

The spots are fixed points on your screen. If you move the game to another monitor or change
its size, set both spots again.

Keep the PC awake while it runs: Windows **Settings > System > Power > Sleep: Never**.

## Settings

Saved in `settings.json` next to the exe. The tray menu changes the common ones; edit the file
(then restart the app) for the rest:

| Name | Default | Meaning |
| --- | --- | --- |
| `volume` | `75` | Horn volume, 0-100 |
| `alert_on_maybe` | `false` | Alert on unconfirmed reports too |
| `ruleset` | `us-pvp` | Also `us-rppvp`, `eu-pvp`, `eu-rppvp` |
| `poll_seconds` | `5` | Check interval, minimum 5 |
| `early_alert` | `true` | Alert on the first fresh player report instead of waiting for confirmation |

## Building from source

Needs Python 3.11+ on Windows.

```powershell
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --onefile --noconsole --name HordeWatch --icon icon.ico --version-file version_info.txt --add-data "icon.png;." --add-data "alert.wav;." horde_watch.py
```

The exe lands in `dist\`. `python test_watcher.py --live` checks the alert logic and prints the
current status.

Status data by [Horde Open](https://hordeopen.com).
