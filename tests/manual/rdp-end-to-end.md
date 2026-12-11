# Remote Desktop end to end (hand check)

The automated checks stop where Orbit hands off to Windows:
- `scripts/edge/windows-checks.sh` (B07) confirms that `mstsc.exe` starts with the right `/v:` address, and that a profile link writes the right `.rdp` file.
- Milestone 18 confirms that an imported profile is saved, downloaded and exported intact.

No automated check opens a real session. This hand check does: from your own Windows PC, it connects to the Windows 11 test VM, which has Remote Desktop switched on (see [Windows 11 test VM](../../docs/HANDOFF.md#windows-11-test-vm)).

About 10–15 minutes. Run it after changing `windows/OrbitRdpLauncher.ps1`, the installer, or how Orbit builds `.rdp` files, and before a release that touches Remote Desktop.

## Before you start

- **The PC you test from:** Windows, with Edge or Chrome and Orbit open from this repository or the team ZIP.
- **The target:** the test VM, `10.31.31.238`, reachable from that PC. Remote Desktop must be on: Settings → System → Remote Desktop.
- **An account on the VM** that may sign in over Remote Desktop. You type its password into Windows' own sign-in box. Orbit never asks for it or stores it.
- **The helper,** for parts 1 and 2, installed on the PC: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\windows\Install-OrbitRdp.ps1`. Uninstall it afterwards if it wasn't installed before.
- **Make a test profile.** Save the text below as `e2e-test.rdp`. Remote Desktop Connection's **Save As** also works: set the computer to `10.31.31.238`, the display to 1280 × 800 windowed, and turn off printers.

  ```text
  full address:s:10.31.31.238
  screen mode id:i:1
  desktopwidth:i:1280
  desktopheight:i:800
  redirectclipboard:i:1
  redirectprinters:i:0
  prompt for credentials:i:1
  ```

  The settings are chosen so you can see them work: a 1280 × 800 window instead of full screen, a working clipboard, and no redirected printers.

## In Orbit

Open **Settings → Edit links** and add the two test links. Use a new sun, or remove them afterwards.
- **Host only:** a planet named `E2E host`, Kind **Windows Remote Desktop**, computer `10.31.31.238`.
- **Profile:** a planet named `E2E profile`, Kind **Windows Remote Desktop**. Choose **Import .rdp file** and pick `e2e-test.rdp`. The computer field should fill with `10.31.31.238`, and the note should say the settings were imported.

## 1. Host only, through the helper

1. Settings → **Remote Desktop launch**: choose **Open mstsc.exe**.
2. Open `E2E host` from the Galaxy. When the browser asks whether to open the Orbit Remote Desktop app (the wording varies by browser), allow it.
3. **Expect:** Remote Desktop Connection opens straight to a sign-in box for `10.31.31.238`. There is no file download, and nothing in `%LOCALAPPDATA%\Orbit\Connections`.
4. Sign in. **Expect:** the session connects and shows the VM's desktop.
5. Disconnect. Use the X on the connection bar or Start → Disconnect, not Sign out, so the VM stays as it was.

## 2. Imported profile, through the helper

1. Open `E2E profile`.
2. **Expect:** the Remote Desktop Connection window opens with the profile loaded and `10.31.31.238` as the computer. The helper starts it with `/edit`, so it waits for you rather than connecting at once. `%LOCALAPPDATA%\Orbit\Connections\10.31.31.238.rdp` holds the profile's settings with no password line. The helper leaves this file in place.
3. Optionally, open **Show Options → Display**: it should show 1280 × 800.
4. Select **Connect** and sign in. **Expect:**
   - the session opens in a **1280 × 800 window**, not full screen;
   - text copied on the PC pastes into Notepad on the VM (clipboard on);
   - the VM's **Printers & scanners** list shows no printers redirected from your PC.
5. Disconnect.

## 3. Download, with no helper

1. Settings → **Remote Desktop launch**: choose **Download .rdp file**.
2. Open `E2E profile`. **Expect:** the browser downloads an `.rdp` file. Opening it connects to `10.31.31.238` and asks you to sign in, and the session has the same 1280 × 800 window and clipboard as in part 2.
3. Open `E2E host`. **Expect:** a downloaded file that connects to `10.31.31.238` with Windows' default settings.
4. Delete the downloaded files.

## Afterwards

- Remove the two test links, or reset the workspace.
- Uninstall the helper if you installed it for this check: `.\windows\Uninstall-OrbitRdp.ps1`. It saves a `.reg` backup first.
- Delete `e2e-test.rdp`, and `%LOCALAPPDATA%\Orbit\Connections\10.31.31.238.rdp` if it is still there.
- **Record the result** in `docs/TEST_MATRIX.md`: the date, Orbit version, the PC's Windows build and browser, and the result of each part. Note anything that differed: a setting that didn't apply, an extra prompt, a file left behind.

## If something fails

- **Nothing happens when you open the link:** the helper isn't installed, or the browser prompt was dismissed. Rerun the installer, or try part 3.
- **"Could not connect":** check that you can reach the VM from the PC, and that Remote Desktop is on in the VM. That's a network or Windows problem, not Orbit's.
- **The session connects but a setting is missing:** compare the `.rdp` file Orbit wrote (part 2) or downloaded (part 3) with `e2e-test.rdp`. A missing line is an Orbit bug. If the line is there but has no effect, Windows or a policy on the VM is overriding it.
