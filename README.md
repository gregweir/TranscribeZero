# TranscribeZero

[![Latest release](https://img.shields.io/github/v/release/gregweir/TranscribeZero)](https://github.com/gregweir/TranscribeZero/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Record offline on the Cardputer Zero. Transcribe on your own network.**

TranscribeZero turns the Linux Cardputer Zero into a pocket recorder for voice notes, interviews, and meetings. Recordings are saved to microSD, even when you're offline. When your Ollama server is reachable, the Zero sends it the audio for transcription and saves the returned text alongside the original WAV. The app runs on the Cardputer Zero and Cardputer Zero Lite with Linux installed. The built-in microphone is all you need to record. Network access and a compatible Ollama server are required only for transcription. The Zero produces speech-to-text transcripts. The desktop companion can translate saved transcripts.

## Why I built it

I wanted the convenience of a dedicated AI voice recorder without buying another device or paying a recurring transcription fee. The Cardputer Zero's built-in microphone, microSD storage, and Wi-Fi already gave me what I needed to record and sync. [Cardputer Zero hardware](https://docs.m5stack.com/en/CardputerZero)

TranscribeZero is open source and requires no subscription. Run the open-source Ollama software with a local audio model on a computer you control. With that setup, your recordings and transcripts stay on your own devices and network. The optional Linux and Windows desktop apps let you export, play, and read recordings and review speaker labels and translate saved transcripts.

| Linux | Windows 11 |
| :---: | :---: |
| <a href="docs/images/desktop-linux.png"><img src="docs/images/desktop-linux.png" alt="TranscribeZero Desktop on Linux showing a sample meeting transcript" width="350"></a> | <a href="docs/images/desktop-windows.png"><img src="docs/images/desktop-windows.png" alt="TranscribeZero Desktop on Windows 11 showing a sample meeting transcript" width="350"></a> |

## Install on the Cardputer Zero

Download the [Cardputer Zero 0.2.0 ARM64 package](https://github.com/gregweir/TranscribeZero/releases/download/v0.2.0/transcribezero_0.2.0-1_arm64.deb) and its [SHA-256 checksums](https://github.com/gregweir/TranscribeZero/releases/download/v0.2.0/SHA256SUMS). For a computer, see [Install the desktop companion](#install-the-desktop-companion).

To build the Debian packages from source, use Python 3, Pillow (`python3-pil`) and `dpkg-deb`.

```sh
/usr/bin/python3 packaging/build_deb.py
cd dist
sha256sum -c --ignore-missing SHA256SUMS
```

Transfer the package to the Zero using its SSH or ADB connection. From the folder containing the package **on the Zero**, install it with:

```sh
sudo apt install ./transcribezero_0.2.0-1_arm64.deb
```

Open **TranscribeZero** in APPLaunch. If you only want to record, you can start immediately.

| Key | Action |
| --- | --- |
| **Enter** | Start recording or stop and save |
| **S** | Sync all queued recordings now |
| **C** | Open server settings |
| **F / X** or **Fn+F / Fn+X** | Browse recordings or scroll through a transcript. In settings, plain F and X type letters. |
| **T** | Read the selected recording's transcript |
| **D** | Open Recordings & Storage |
| **Esc** | Go back or exit. Exiting ends and saves an active recording. |

Audio capture uses the system's default PulseAudio input, including a PipeWire-managed PulseAudio input. The app records 16 kHz mono audio. A recording stops after 119 minutes. Very long recordings need free space for both the temporary recording and the final WAV during saving.

## Connect your own Ollama server

1. Install an Ollama release with the file transcription endpoint. TranscribeZero was tested with Ollama **0.40.13** on Linux. Pull an audio-capable model on the server.

   ```sh
   ollama pull lfm3-audio:latest
   ```

2. Check that Ollama can return a transcript. Run this on the server with a short WAV containing speech.

   ```sh
   curl --fail-with-body --silent --show-error \
     --form 'model=lfm3-audio:latest' \
     --form 'file=@voice-note.wav;type=audio/wav' \
     http://127.0.0.1:11434/v1/audio/transcriptions
   ```

   A successful response contains a JSON `text` field. [Ollama transcription API](https://github.com/ollama/ollama/blob/v0.40.13/docs/api/openai-compatibility.mdx#v1audiotranscriptions)

3. Make the service reachable from the Zero.

   - **Trusted home LAN.** Enter your server's LAN address and port and leave the token blank. Ollama defaults to loopback. If necessary, use `OLLAMA_HOST` to bind to a LAN interface and use the server firewall to limit access to your trusted network. Audio sent over HTTP is unencrypted. [Ollama LAN setup](https://docs.ollama.com/faq#how-can-i-expose-ollama-on-my-network)
   - **Authenticated endpoint.** Put Ollama behind an HTTPS reverse proxy that validates a bearer token. Forward `POST /v1/audio/transcriptions` to Ollama and allow a request body and upstream timeout sufficient for your recordings. Pass the streamed response through without buffering so the Zero can display progress. Use a certificate trusted by the Zero. Enter the proxy URL and token in the app. Local Ollama itself expects no authentication. [Ollama authentication](https://docs.ollama.com/api/authentication), [reverse proxy setup](https://docs.ollama.com/faq#how-can-i-use-ollama-with-a-proxy-server)

4. Press **C** in the app. Enter the URL and exact model tag, and add a token only if your proxy requires one. Move between settings with **Tab** or the arrows. Use **Space** to turn **Auto sync** on, then press **Enter** to save. Automatic sync is off until you opt in. If you prefer to enter a long URL or token over SSH, exit the app and run `transcribezero --configure` as the same user who launches it. The terminal hides the token while you type. Enter the token again if you change the server URL.

5. Record and save a short clip. With auto sync on, the app tries immediately after saving. If the server is unavailable, the app keeps the WAV and tries again every 30 seconds while open. On the next launch, it picks up queued audio. Press **S** to request a retry or sync once with auto sync off. If a request is already running, the app finishes that attempt first. The sync status shows each part Ollama returns. Check that **Text ready** appears, then press **T**.

## Install the desktop companion

TranscribeZero Desktop 0.3.0 works with TranscribeZero 0.2.0 on the Cardputer Zero. Verify either desktop download with the [desktop SHA-256 checksums](https://github.com/gregweir/TranscribeZero/releases/download/v0.3.0/SHA256SUMS).

On **Debian or Ubuntu**, download the [Linux desktop package](https://github.com/gregweir/TranscribeZero/releases/download/v0.3.0/transcribezero-desktop_0.3.0-1_all.deb). Use your system package installer or run the following from the download folder.

```sh
sudo apt install ./transcribezero-desktop_0.3.0-1_all.deb
```

Open **TranscribeZero Desktop** from the applications menu.

On **Windows 11 x64**, download the [portable Windows ZIP](https://github.com/gregweir/TranscribeZero/releases/download/v0.3.0/transcribezero-desktop_0.3.0-1_windows-x64.zip). Extract the entire ZIP and launch `TranscribeZero.exe` inside the extracted folder. The app uses the Windows OpenSSH Client feature to copy recordings over SFTP. For playback it opens WAVs in your default audio player. Windows stores desktop settings and speaker models under `%LOCALAPPDATA%\transcribezero`.

### Connect the desktop and the Zero

Enable SSH on the Zero and arrange key-based access for the user who runs TranscribeZero. Enter that account and host in **Zero SSH host**, for example `your-user@CARDPUTER_IP`. The desktop uses the keys and trusted host fingerprints already configured in OpenSSH. Use Terminal on Linux or PowerShell on Windows to establish the first connection. Verify the displayed host fingerprint against the Zero and set up a key if SSH still asks for an account password.

Use **Browse** to choose the folder where you want to keep WAV files and transcripts. The default is `~/Documents/TranscribeZero`. Use **Custom Zero folder** only if you launch the device app with a custom `--data-dir`. Select **Save Settings** to remember your choices.

## Copy and verify recordings

Select **Export & Verify Backup** on the desktop. The companion copies saved WAV files and finished transcripts, keeps existing computer files, and verifies matching pairs with SHA-256. The Zero shows **Backed up** after successful verification. Select a recording in the desktop app to read its transcript or play the audio. **Open Export Folder** opens the same files in your file manager.

## Free space on the Zero

On the Zero, press **D** for **Recordings & Storage**. It shows free space and how much storage the verified pairs could reclaim. Press **Enter** to review the number of eligible pairs and press **D** to confirm removal. Press **Esc** to cancel. These steps work while the Zero is offline.

**Backed up** records the result of the last successful desktop verification. Keep the computer copies in your archive and check they are still available before confirming. If you edited a copy or moved your archive, use **Export & Verify Backup** again to refresh the status. The Zero also rechecks its WAV and transcript before removing the confirmed pair. Pending audio and pairs with withdrawn or changed backup receipts stay on the Zero.

## Translate a transcript on your computer

In **Translation**, set **Ollama server** to the address of an Ollama instance on your computer or trusted network, then select **Save Server**. The default is `http://127.0.0.1:11434`. Use a trusted network for HTTP since it sends transcript text unencrypted. Install the models you need on that server.

```sh
ollama pull translategemma:4b
ollama pull gemma4:e4b
```

`translategemma:4b` covers most languages. `gemma4:e4b` is used for translations to or from Punjabi, Tagalog, or Cantonese. Select a recording with a finished transcript, choose the **Transcript language** and **Translate to**, then select **Translate**. The desktop saves the result beside the recording as `<recording>.translation.<source>.<target>.txt`. The original transcript and WAV stay available. Each direction has its own file.

Cantonese and Punjabi in Shahmukhi are experimental. The translation picker works with text. Transcribing audio in the selected language depends on the speech model that produced the original transcript.

## Generate a transcript report

The report feature is available in **TranscribeZero Desktop 0.4.0 Preview 1**. Download the [Debian or Ubuntu package](https://github.com/gregweir/TranscribeZero/releases/download/v0.4.0-preview.1/transcribezero-desktop_0.4.0.preview.1-1_all.deb) or the [portable Windows 11 x64 ZIP](https://github.com/gregweir/TranscribeZero/releases/download/v0.4.0-preview.1/transcribezero-desktop_0.4.0.preview.1-1_windows-x64.zip). Use the [preview SHA-256 checksums](https://github.com/gregweir/TranscribeZero/releases/download/v0.4.0-preview.1/SHA256SUMS) to verify the download.

Choose a recording with a saved transcript, open **Report**, and select **Generate Report**. The app uses the Ollama server saved under **Translation**. Install the report model on that server.

```sh
ollama pull gemma4:e4b
```

The report includes an executive summary and notes organized by topic. Decisions, action items, and open questions appear when the model finds them in the transcript. The app saves the report as `<recording>.report.md` next to the original transcript and WAV. You can keep browsing or playing recordings while it works. Review the report against the transcript before sharing it.

## Label speakers on your computer

In the desktop companion, select **Set Up Speakers** once to download the optional libraries and models. Pick a recording, open **Speaker Transcript**, and select **Label Speakers**. If you know the number of speakers, enter it before labeling. Processing runs locally and can take time for long meetings.

**Standard** is the default detector. To try **Nemotron (experimental)** on Windows 11 x64 or a 64-bit x86 or ARM Linux desktop, select it under **Detector**, then click **Set Up Speakers**. The extra download is about 117 MB. Nemotron runs on the desktop CPU and estimates the speaker count. Select **Label Speakers** or **Re-label Speakers** to use it on the current WAV. Short replies and overlapping voices can still be missed or assigned incorrectly. [Nemotron model](https://huggingface.co/nvidia/Nemotron-3-Diarization), [NeMo Speech runtime](https://github.com/NVIDIA/NeMo-Speech.cpp)

The speaker pass saves a separate timestamped `.speakers.txt` and a corresponding `.speakers.json` next to the WAV and original Ollama transcript. To rename a speaker, select their label, enter a name, and choose **Save Name**. An explicit English self-introduction such as “My name is Priya” can produce a suggestion. **Use Suggestion** fills the name field for review, and **Save Name** applies it to that recording. Check labels when people overlap or when a name was spoken unclearly.

If one voice appears under several labels, enter the known speaker count and select **Re-label Speakers** to run detection again. A known count can still produce incorrect assignments. Use **Correct Labels** to assign a turn to the right speaker or add a missing speaker. If two labels represent the same person, select one of their turns, choose the other label, and check **All turns with this label** before saving. Re-labeling starts a new set of names because the new labels may refer to different people. Previous speaker transcripts and names are archived in `.transcribezero-speaker-history` in your export folder when you re-label or correct a recording.

Both detectors use Faster Whisper for word timestamps, so the speaker transcript wording can differ from Ollama’s transcript. The standard detector uses sherpa-onnx for speaker turns. [Faster Whisper](https://github.com/SYSTRAN/faster-whisper), [sherpa-onnx speaker diarization](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html)

## Command-line tools

Download and extract the [0.2.0 workstation tools archive](https://github.com/gregweir/TranscribeZero/releases/download/v0.2.0/transcribezero_0.2.0-1_workstation.tar.gz) on your computer. The archive also includes the 0.2.0 Linux desktop launcher for a manual install with Python 3.9 or later, Tkinter, Python venv support, OpenSSH, rsync 3, and `xdg-open`. The commands run from the extracted folder with Python 3.9 or later, OpenSSH, and rsync 3 on both machines for export. Use the same SSH user who runs TranscribeZero on the Zero.

```sh
cd transcribezero-tools
./transcribezero-export configure your-user@CARDPUTER_IP
./transcribezero-export export --record-backup
```

The default destination is `~/Documents/TranscribeZero`. To choose another folder, pass its path after the SSH host in `configure`. The command saves your settings in `~/.config/transcribezero/export.json`, or under `$XDG_CONFIG_HOME` when set. SSH handles authentication. If you started the device app with a custom `--data-dir`, pass the same absolute path to `configure --remote-data-dir`.

Export copies saved WAV files and any matching transcripts. It leaves your originals on the Zero and skips files already on your computer. The new command requires the corresponding device package and can export recordings made with older versions. The original `scripts/export-recordings.sh` remains available for earlier device packages.

```sh
./transcribezero-export cleanup
./transcribezero-export cleanup --apply
```

The command-line cleanup path checks the computer copies and asks you to type `DELETE`. Close the app on the Zero first when applying cleanup from the command line. For speaker labeling from the command line, create a Python environment for the optional models and libraries.

```sh
python3 -m venv ~/.local/share/transcribezero/speaker-env
. ~/.local/share/transcribezero/speaker-env/bin/activate
python -m pip install 'faster-whisper>=1.2,<2' 'sherpa-onnx>=1.12,<2'
./transcribezero-speakers setup
./transcribezero-speakers label /path/to/meeting.wav --speaker-count 2
./transcribezero-speakers rename /path/to/meeting.wav 1 "Interviewer"
./transcribezero-speakers rename /path/to/meeting.wav 2 "Guest"
```

Omit `--speaker-count` to estimate the number of voices. Use `--detector nemotron` with both `setup` and `label` to try Nemotron. Nemotron estimates the count automatically. Add `--replace` to `label` to archive existing labels and run detection again. To preview spoken-name suggestions, run `transcribezero-speakers suggest-names /path/to/meeting.wav`. To regenerate the text from saved labels, run `transcribezero-speakers show /path/to/meeting.wav --write`.

## Files and troubleshooting

- Audio and transcripts live in `~/.local/share/transcribezero/recordings/`, or under `$XDG_DATA_HOME/transcribezero/recordings/` when set. Each recording has a `.wav` and, after successful sync, a matching UTF-8 `.txt`. An empty text file means the server returned an empty transcript.
- The app retains both files. If the app or device stops during capture, it attempts to recover the captured samples when you reopen it. Leave `.pcm.part` files in place for recovery. If storage fills up while saving, make room before reopening.
- For **Waiting for server**, check the Zero's Wi-Fi and test the same LAN URL from another device. If the model or route is unavailable, check the exact tag and repeat the terminal upload above. To sync once from SSH, exit the app and run `transcribezero --sync`.
- If the server rejects an upload as too large, the app keeps the WAV and tries smaller queued recordings. After raising the endpoint's upload limit, press **S** to retry.
- If recording fails or is silent, check the system mic in the Cardputer Zero's audio test. List input sources with `pactl list short sources`. To specify a source, exit the app and use `transcribezero --configure`. A headset microphone can be selected through the system's available audio inputs.
- Recordings and settings stay in the launcher user's data directory. Back up that directory before replacing the boot card. The app keeps the access token in its owner-readable settings file on the device.

## Verify a build

Run the automated tests on Linux with Python, Pillow, `dpkg-deb` and rsync.

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

To build just the Linux desktop package, run `/usr/bin/python3 packaging/build_deb.py --desktop-only`.

To build the portable ZIP on Windows 11 x64, use a 64-bit Python 3.13 build environment with PyInstaller, Pillow, Faster Whisper, and sherpa-onnx. Run `python packaging/build_windows.py` from that environment. Verify the generated `dist/windows/SHA256SUMS` against the ZIP before distributing it.

On a physical Zero, open the installed app through APPLaunch. Record a short clip with Wi-Fi off, then reconnect and confirm that a transcript arrives. With the app still open on the Zero, export the clip from the desktop and confirm it shows **Backed up**. On the Zero, open **D Storage**, review, cancel, then confirm cleanup of a disposable recording. Check the desktop WAV and transcript after removal. Leave a queued recording on the Zero during this test and confirm it remains available.

## License and maintainer

TranscribeZero is released under the [MIT License](LICENSE). Maintained by Greg Weir VA1GW.
