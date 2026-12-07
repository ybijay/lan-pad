# LAN Pad

Share text, images and files between your devices on the local network,
instantly. Run one small server on any Windows, macOS or Ubuntu machine, then
open it in a browser on every other device. Anything you paste, type or drop
shows up everywhere at once.

> Status: milestone 3 of 4: text, images, files, private pads and PINs.
> Automatic discovery and a QR code come next.

## Features

- **Instant sync.** New cards appear on every open browser in real time over a WebSocket.
- **Text and Markdown.** Markdown is detected as you type and rendered on every device, with a toggle to see the raw text.
- **Images and files.** Paste a screenshot, drop files anywhere on the page, or pick them with the paperclip. Images show inline; anything else (audio, video, archives, binaries) is shared as a download. Up to 1 GB per file by default, with upload progress.
- **Auto-save.** Images and files from other devices save straight to your Downloads folder. Turn it off per device with the Auto-save switch.
- **Private pads.** Create a pad of your own and lock it with a PIN. Only devices that enter the PIN can see it or its live updates. Share the PIN with the people you choose.
- **Locked cards.** Tap the lock in the composer to protect a single note, image or file with a PIN. Everyone else sees a locked placeholder until they enter it.
- **Join PIN.** Start the host with `--pin` and every new device must enter that PIN once before it can use the pad.
- **Paste anywhere.** Press Cmd+V or Ctrl+V anywhere on the page to share what is on your clipboard.
- **One-click copy.** Copy any card back to the clipboard on another device.
- **No install on clients.** Any modern browser works. No accounts, no cloud: everything stays on the host.
- **Light and dark mode**, following your system setting.

## Run it

You need Python 3.10 or newer on the host.

```bash
pipx install git+https://github.com/ybijay/lan-pad
lanpad
```

Or from a clone:

```bash
git clone https://github.com/ybijay/lan-pad
cd lan-pad
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
lanpad
```

`lanpad` prints the addresses to open, for example:

```
  LAN Pad 0.1.0
  Data:  /home/you/.local/share/lanpad
  Local: http://localhost:8765
  LAN:   http://192.168.1.20:8765
```

Open the LAN address in a browser on your other devices.

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--port` | `8765` | Port to listen on |
| `--host` | `0.0.0.0` | Address to listen on |
| `--data-dir` | see below | Where cards and files are stored |
| `--max-size` | `1024` | Largest file allowed, in MB |
| `--pin` | none | Join PIN (4 to 8 digits) every device enters once |

Cards and files are kept until someone deletes them, in the standard data folder for each system:

| System | Data folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\LANPad` |
| macOS | `~/Library/Application Support/LANPad` |
| Ubuntu / Linux | `~/.local/share/lanpad` |

### Firewall and browser prompts

- **Windows:** the first run asks whether to allow Python on private networks. Choose **Allow**.
- **macOS:** if asked whether Python may accept incoming connections, choose **Allow**.
- **Auto-save:** the first time a file arrives, the browser may ask once whether this site can download several files. Choose **Allow**.
- **Ubuntu:** if `ufw` is enabled, run `sudo ufw allow 8765/tcp`.

## Security note

LAN Pad is meant for a trusted home or office network.

- PINs are never stored. The host keeps only salted scrypt hashes, and after 5 wrong tries in a minute a device has to wait a minute.
- Without `--pin`, anyone who can reach the host's address can use the Main pad.
- A PIN keeps cards and pads private from other people using LAN Pad. It is **not** encryption: LAN Pad uses plain HTTP, so someone capturing traffic on your network could read what is sent.
- Changing a pad's PIN signs out every device that joined with the old one. Changing `--pin` makes every device enter the new join PIN.

## Development

```bash
pip install -e '.[test]'
pytest
```

Tests run on Windows, macOS and Ubuntu in GitHub Actions.

## License

MIT
