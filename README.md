# LAN Pad

Share text, images and files between your devices on the local network,
instantly. Run one small server on any Windows, macOS or Ubuntu machine, then
open it in a browser on every other device. Anything you paste, type or drop
shows up everywhere at once.

> Status: milestone 2 of 4, text, images and files. Private pads with PINs and
> automatic discovery come next.

## Features

- **Instant sync.** New cards appear on every open browser in real time over a WebSocket.
- **Text and Markdown.** Markdown is detected as you type and rendered on every device, with a toggle to see the raw text.
- **Images and files.** Paste a screenshot, drop files anywhere on the page, or pick them with the paperclip. Images show inline; anything else (audio, video, archives, binaries) is shared as a download. Up to 1 GB per file by default, with upload progress.
- **Auto-save.** Images and files from other devices save straight to your Downloads folder. Turn it off per device with the Auto-save switch.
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

LAN Pad is meant for a trusted home or office network. It uses plain HTTP, and in
this version anyone who can reach the host's address can read and post cards.
A join PIN and private pads are planned for milestone 3.

## Development

```bash
pip install -e '.[test]'
pytest
```

Tests run on Windows, macOS and Ubuntu in GitHub Actions.

## License

MIT
