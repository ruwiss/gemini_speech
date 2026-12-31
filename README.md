# Gemini Speech

Tray dictation for Windows, macOS, and Linux. Press a shortcut, speak, press it again, and the text is pasted where you were typing.

The app calls the Gemini Developer API. Press `Alt+Z` to start and press it again to stop. The app writes what you said with `gemini-3.5-transcribe-live`. Settings can switch that to hold-to-talk. Press `Alt+X` to translate with `gemini-3.5-live-translate-preview` into English or the language you pick in Settings. `Esc` cancels the recording. On Windows the words sit next to the pointer. On macOS and Linux they sit in a bar at the bottom center of the screen, above the Dock or panel. The tray icon records in the spoken language. Right-click it for Settings, Transcript, and Quit.

Under **Settings → Dictation → Model**, choose Gemini 3.5 Transcribe Live (default) or Gemini Transcribe Live 1. Both support Turkish and sessions up to 10 minutes. The choice applies to dictation only. Pick the microphone in Settings. There is no browser cookie, extension, or ffmpeg in this path.

Smart transcription is the default. It removes filler words and can revise earlier sentences when you dictate edits. Temiz writes your words literally and then removes only hesitations, filler words and accidental repeats. It does not follow spoken edits or summarize. Doğal keeps every word, including fillers. Switch modes under **Transcript** in the tray menu or in Settings.

After a long Smart recording, the app waits up to 12 seconds for Gemini to finish formatting pending speech. If only the preview is available after retrying, check the last part for unprocessed words or editing commands.

Temiz sends the finished transcript to `gemini-3.5-flash-lite`, and also to `gemini-3.1-flash-lite` when the first is slow or fails. This uses extra API quota and usually adds about a second, up to 8. The app compares each part of the answer with the original. A part that fails or changes too much is pasted as spoken, and the indicator says so.

The dictionary stays on your computer and is not sent to Gemini, because unclear audio could make Gemini write dictionary words you never said. After transcription, the app applies your replacements and also corrects words that sound like your correct spellings, including Turkish suffixes: `Cloud kodda` becomes `Claude Code'da`. Entries longer than five words or 60 characters are only used for exact replacement.

### Connection failures and recovery

If the selected dictation model disconnects, is overloaded, or times out, keep speaking. The microphone keeps recording. The app retries once with the other dictation model, replaying the audio from the beginning at normal speed. This can take as long as the recording and uses additional API quota. The indicator shows progress after you stop. Your preferred model stays selected for the next recording. Translation uses its own model and supports manual retry only.

If transcription fails, the latest failed recording stays in memory. Any partial text is copied to the clipboard. Right-click the tray icon and choose **Retry last recording** to try again with the current key and selected model. The original mode, language and audio processing settings are preserved. Manual retries copy the result to the clipboard. On Windows, automatic retries also copy instead of pasting if the active window changed during processing.

**Forget recording** clears the saved audio. A successful manual retry, a newer failed recording, or quitting the app also clears it. Audio is never saved to disk by the app. Automatic installation of updates waits while a recording is available for recovery. **Esc** cancels an active recording or transcription. Cancelling a manual retry keeps the saved audio.

If you would rather use a signed-in Google session and no API key, the older build is in [`cookie-fallback`](cookie-fallback).

## Requirements

- Windows, macOS, or Linux
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)
- Python 3.11+ to run from source
 
## Run from source

```bash
pip install -r requirements.txt
python -m gemini_speech
```

The first window asks for the API key. Settings are stored here:

| System | Config |
| --- | --- |
| Windows | `%APPDATA%\GeminiSpeechAPI\config.json` |
| macOS | `~/Library/Application Support/GeminiSpeechAPI/config.json` |
| Linux | `${XDG_CONFIG_HOME:-~/.config}/GeminiSpeechAPI/config.json` |

## Shortcuts

| Action | Default |
| --- | --- |
| Record | `Alt+Z`, press to start and stop |
| Keys | Press to toggle. Hold is in Settings |
| Translate | `Alt+X`, press to start and stop |
| Language | English |
| Transcript | Smart |
| Microphone | System default |
| Cancel | `Esc` |

Translate pastes the speech in the language selected in Settings. Upgrades keep saved languages, shortcuts, and transcript modes. Record and Translate cannot share one shortcut. The same press or hold choice applies to both. An older install with no Keys value uses press to toggle.

Paste types the text into the window you were using. On Windows, the app returns to the window and input where recording started. If it cannot, the text stays on the clipboard. Some apps, including browsers, manage their own inputs, so only the window can be restored there. If that keystroke does not land, the text stays on the clipboard and **Copy text** appears in the tray menu. A successful paste leaves that item hidden.

## Releases

Publishing a GitHub release builds the installers and attaches only these files:

| System | File |
| --- | --- |
| Windows | `GeminiSpeechAPI-Setup.exe` |
| macOS | `GeminiSpeechAPI-macos.dmg` |
| Linux | `GeminiSpeechAPI-linux.tar.gz` |

The Windows setup is per user and can start with Windows. On macOS, open the app from the disk image.

On Linux (including CachyOS / Arch), unpack and run the installer:

```bash
tar -xzf GeminiSpeechAPI-linux.tar.gz
./GeminiSpeechAPI/install.sh
```

That puts the app under `~/.local/share/GeminiSpeechAPI`, adds a desktop entry, and links `gemini-speech-api` into `~/.local/bin`. Uninstall with `~/.local/share/GeminiSpeechAPI/uninstall.sh`.

On Wayland (CachyOS default), KDE and Hyprland keep that bar at the bottom center of the screen you are using. Other compositors show the same window and place it themselves. Paste goes back to the window you were typing in. The text is always copied. If the account cannot open `/dev/uinput` and `ydotool` / `wtype` are not installed, KDE asks once to allow input control.

For a system-wide Arch / CachyOS package after the release asset exists:

```bash
curl -LO https://raw.githubusercontent.com/ruwiss/gemini_speech/main/packaging/arch/PKGBUILD
makepkg -si
```


The installed app checks GitHub a few seconds after it starts, and again every six hours. When a newer release is published, it downloads that installer and updates itself. A checkout started with `python -m gemini_speech` is left as it is.

To build locally:

```bash
pip install -r requirements.txt pyinstaller
python packaging/build.py
```

Windows also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php).

## Cookie fallback

[`cookie-fallback`](cookie-fallback) is the previous tray app. It talks to Gemini's web speech service with a browser cookie instead of an API key. A browser extension keeps that cookie fresh while Brave, Chrome, Edge, or Chromium is open. It needs ffmpeg. See its own README to run it.
