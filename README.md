<img src="assets/icon.png" width="72" align="right" alt="">

# Spotify Ring Search

A small, fast Spotify search popup for the **Logi Options+ Actions Ring** on Windows.
Click the slot in your ring, type a song, press Enter, and it plays on this PC.

![Search results](docs/results.png)

- Live search with album covers as you type
- **Enter** plays the track on this PC, **Shift+Enter** adds it to the queue
- Always plays on *this* computer, even if Spotify was last playing on another device (phone, laptopâ€¦)
- Keeps the music going: the track starts inside its album, and Spotify's **Autoplay** continues with similar songs when the album ends
- Opens Spotify for you if it isn't running
- Windows 11 look: rounded corners, shadow, crisp text on high-DPI screens
- Zero dependencies: only the Python standard library (album art is decoded with Windows' built-in GDI+)
- Uses no resources when closed: it isn't a background app. It starts in ~0.65 s, uses ~50 MB RAM while open and 0% CPU when idle

| Empty | First-time setup |
|---|---|
| ![Empty search](docs/empty.png) | ![First-time setup](docs/setup.png) |

## Requirements

- Windows 10 or 11 (rounded corners need Windows 11)
- [Python 3.9+](https://www.python.org/downloads/windows/) with Tkinter (included in the standard installer)
- **Spotify Premium**: Spotify only allows controlling playback through its API for Premium accounts
- The Spotify desktop app
- [Logi Options+](https://www.logitech.com/software/logi-options-plus.html) with a device that supports the Actions Ring

## Setup

### 1. Create a Spotify app (one time, ~3 minutes)

1. Go to the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and sign in.
2. Click **Create app** and fill it in:
   - **App name / description:** anything, e.g. `Ring Search`
   - **Redirect URI:** `http://127.0.0.1:8888/callback`. Type it exactly like this and click **Add**.
   - **APIs used:** tick **Web API**
3. Save, open the app's **Settings** and copy the **Client ID**.
   You don't need the Client Secret: the app signs in with PKCE.

> Apps in Spotify's *development mode* only work for the account that owns them and for users
> you add under **User Management**. Add anyone else who will use your Client ID there.

### 2. Get the code

```powershell
git clone https://github.com/deniz-ozkan/spotify-ring-search.git
cd spotify-ring-search
```

Or download the ZIP and extract it to a folder you will keep. The shortcut points to this folder.

### 3. Create the shortcut

```powershell
powershell -ExecutionPolicy Bypass -File .\create-shortcut.ps1
```

This creates a **Spotify Search** shortcut in the folder and in the Start menu.
Logi Options+ builds its app list from the Start menu, which is why the shortcut goes there.

### 4. Sign in

Open **Spotify Search** from the Start menu once:

1. Paste your **Client ID** and press **Enter**.
2. Your browser opens Spotify's consent page. Approve it.
3. Back in the popup you'll see *Spotify connected*. You only do this once.

### 5. Add it to the Actions Ring

1. Quit Logi Options+ completely (also from the system tray) and open it again, so it picks up the new Start menu entry.
2. Select your device â†’ **Actions Ring** â†’ click an empty slot.
3. Choose **Open application** â†’ **Spotify Search**.

If it still isn't listed, restart Windows once.

## Usage

| Key | Action |
|---|---|
| Type | Live search |
| â†‘ / â†“ or mouse hover | Select a result |
| Enter or click | Play on this PC |
| Shift+Enter or Shift+click | Add to queue |
| Ctrl+Backspace | Delete previous word |
| Esc or click outside | Close |

## Configuration

Settings and the sign-in token are stored in `%USERPROFILE%\.spotify-ring-search\`:

- `config.json`: your Client ID and optional settings
- `token.json`: the Spotify refresh token. It never leaves your PC except to talk to Spotify.

**Playback device:** the Spotify desktop app uses your computer name as its device name, and the app
looks for that device. If Spotify shows your PC under a different name, add it to `config.json`:

```json
{
  "client_id": "â€¦",
  "device_name": "My Desktop"
}
```

To sign out or switch accounts, delete the `.spotify-ring-search` folder.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Python was not found` when running `python` | The `python` command may be the Microsoft Store redirect. The shortcut script uses the `py` launcher instead, so make sure `py --version` works. |
| Spotify Search doesn't appear in Options+ | Quit Options+ from the tray and reopen it, or restart Windows. Check that it shows up in the Start menu. |
| *This PC isn't showing up in Spotify* | Open the Spotify desktop app and sign in. If the name differs from your computer name, set `device_name` (see above). |
| *Spotify refused the request (Premium / permission issue)* | Playback control requires Spotify Premium. |
| *Port 8888 is busy* | Another program uses port 8888. Close it and sign in again. |
| Music stops after the album | Turn on **Autoplay** in Spotify: Settings → Playback. |
| Music plays on another device | Update to the latest version. It always targets this PC. |
| You moved the folder | Run `create-shortcut.ps1` again from the new location. |

## How it works

- **UI:** Tkinter, drawn with custom anti-aliased shapes. Windows 11 rounded corners and the border come from DWM.
- **Auth:** OAuth 2.0 Authorization Code with PKCE and a one-shot local callback server on `127.0.0.1:8888`.
  Scopes: `user-modify-playback-state user-read-playback-state`.
- **Playback:** finds the Spotify Connect device whose name matches this PC and calls `PUT /me/player/play`
  with that `device_id`. If the device is asleep, it transfers playback to it first.
- **What plays next:** the track is started with its album as `context_uri` (plus an `offset` at the track), so
  the album continues and Spotify's Autoplay takes over at the end. A bare `uris` list usually stops after one song.
  The Web API has no "start song radio" call, and Recommendations / Related Artists are closed to new apps,
  so letting Spotify's own Autoplay pick similar songs is the closest option.
  Make sure **Settings → Playback → Autoplay** is on in Spotify.
- **Album art:** downloaded in a small thread pool, then decoded and scaled with GDI+ via `ctypes`.
- **Icon:** generated by `tools/make_icon.py` (stdlib only). Run it again after changing the design.

## License

[MIT](LICENSE). Not affiliated with Spotify or Logitech.
