# LAN Pad

Share text between your devices on the local network, instantly. Run one small
server on any Windows, macOS or Ubuntu machine, then open it in a browser on
every other device. Anything you paste or type shows up everywhere at once.

> Status: milestone 1 of 4, the live text pad. Images and files, private pads
> with PINs, and automatic discovery come next.

## Features

- **Instant sync.** New cards appear on every open browser in real time over a WebSocket.
- **Text and Markdown.** Markdown is detected as you type and rendered on every device, with a toggle to see the raw text.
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
| `--data-dir` | see below | Where cards are stored |

Cards are kept until someone deletes them, in the standard data folder for each system:

| System | Data folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\LANPad` |
| macOS | `~/Library/Application Support/LANPad` |
| Ubuntu / Linux | `~/.local/share/lanpad` |

### Firewall

- **Windows:** the first run asks whether to allow Python on private networks. Choose **Allow**.
- **macOS:** if asked whether Python may accept incoming connections, choose **Allow**.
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
