# LAN Pad

Share text, images and files between your devices on the local network,
instantly. Run one small server on any Windows, macOS or Ubuntu machine, then
open it in a browser on every other device. Anything you paste, type or drop
shows up everywhere at once.

## Features

- **Instant sync.** New cards appear on every open browser in real time over a WebSocket.
- **Text and Markdown.** Markdown is detected as you type and rendered on every device, with a toggle to see the raw text.
- **Images and files.** Paste a screenshot, drop files anywhere on the page, or pick them with the paperclip. Images show inline; anything else (audio, video, archives, binaries) is shared as a download. Up to 1 GB per file by default, with upload progress.
- **Auto-save.** Images and files from other devices save straight to your Downloads folder. Turn it off per device with the Auto-save switch.
- **Private pads.** Create a pad of your own and lock it with a PIN. Only devices that enter the PIN can see it or its live updates. Share the PIN with the people you choose. Everything in a PIN pad is **encrypted on the host's disk**.
- **Locked cards.** Tap the lock in the composer to protect a single note, image or file with a PIN. Everyone else sees a locked placeholder until they enter it. Locked cards are encrypted on disk too.
- **HTTPS.** Traffic between devices and the host is encrypted, with a certificate LAN Pad makes for itself on first start.
- **Join PIN.** Start the host with `--pin` and every new device must enter that PIN once before it can use the pad.
- **Paste anywhere.** Press Cmd+V or Ctrl+V anywhere on the page to share what is on your clipboard.
- **One-click copy.** Copy any card back to the clipboard on another device.
- **Easy to find.** The host announces itself as `lanpad.local`, prints a QR code in the terminal, and the **Connect** button shows a QR code in the page for phones and tablets.
- **No install on clients.** Any modern browser works. No accounts, no cloud: everything stays on the host.
- **Light and dark mode**, following your system setting.

## Run it

All you need on the host is **Python 3.10 or newer**
([python.org](https://www.python.org/downloads/); on Windows tick
"Add python.exe to PATH" while installing). Nothing else to install.

1. Download LAN Pad: on GitHub click **Code → Download ZIP** and unzip it, or
   `git clone https://github.com/ybijay/lan-pad`.
2. Open a terminal in that folder and run:

   | System | Command |
   | --- | --- |
   | Windows | `py run.py` |
   | macOS / Ubuntu | `python3 run.py` |

The first run sets up a private environment in a `.venv` folder next to
`run.py` and downloads LAN Pad's few dependencies (internet needed once, about
a minute). After that it starts in a second. Options go on the end, for
example `py run.py --pin 2468`. To update, replace the folder with a newer
download (or `git pull`) and run it again. To remove LAN Pad, delete the folder.

On Ubuntu and Debian, Python often comes without its built-in pip installer;
`run.py` then fetches pip from PyPI by itself, so no `sudo` is needed.

<details>
<summary>Prefer a system-wide <code>lanpad</code> command?</summary>

Install it with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/ybijay/lan-pad
lanpad
```

Update with `pipx upgrade lanpad`.
</details>

LAN Pad prints the addresses to open and a QR code, for example:

```
  LAN Pad 1.1.0
  Data:  /home/you/.local/share/lanpad
  Join:  open to anyone on this network (use --pin to require one)
  Local: https://localhost:8765
  Name:  https://lanpad.local:8765
  LAN:   https://192.168.1.20:8765
  HTTPS: browsers warn until you trust LAN Pad's certificate once per device.
         Get it from https://192.168.1.20:8765/lanpad-ca.crt (see README).
         Its SHA-256 fingerprint: 8A:0B:...:B4:7E
```

On your other devices, scan the QR code with the camera or open one of the
addresses in a browser. Addresses start with **`https://`**. `https://lanpad.local:8765` works on macOS, iOS, most
Linux desktops and recent Windows 10 and 11. If it doesn't resolve on a device
(some Android browsers), use the numbered LAN address instead.

### HTTPS and the browser warning

A LAN has no public domain name, so no public authority can issue LAN Pad a
certificate. Instead, on first start LAN Pad makes its own small certificate
authority (CA) in the data folder (`tls/`) and signs the host's certificate
with it. Until a device trusts that CA, its browser shows a warning such as
"Your connection is not private".

- **Quick way:** click **Advanced → Proceed** (Chrome, Edge), **Show Details → visit this website** (Safari) or **Advanced → Accept the Risk** (Firefox). The connection is still encrypted; you just haven't told the browser that this host is yours.
- **Better way, once per device:** trust LAN Pad's CA. The warning then goes away for good, even if the host's IP address changes later.

Download the CA from `https://HOST:8765/lanpad-ca.crt` (or **Connect → Get this
host's certificate** in the page). To be sure it is your host's, compare its
SHA-256 fingerprint with the one the host prints at start.

| Device | How to trust it |
| --- | --- |
| **Windows** (Edge, Chrome) | Double-click `lanpad-ca.crt` → **Install Certificate** → **Current User** → **Place all certificates in the following store** → **Browse** → **Trusted Root Certification Authorities** → Finish → Yes. Or in PowerShell: `Import-Certificate -FilePath "$HOME\Downloads\lanpad-ca.crt" -CertStoreLocation Cert:\CurrentUser\Root`. Restart the browser. |
| **macOS** (Safari, Chrome, Edge) | Double-click `lanpad-ca.crt` to add it to the **login** keychain. In Keychain Access, double-click **LAN Pad local CA**, open **Trust** and set **When using this certificate** to **Always Trust**. Or in Terminal: `security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db ~/Downloads/lanpad-ca.crt` |
| **iPhone, iPad** | Open the link in Safari and allow the profile download. Settings → **Profile Downloaded** → Install. Then Settings → General → About → **Certificate Trust Settings** → turn on **LAN Pad local CA**. |
| **Android** | Settings → Security → Encryption & credentials → **Install a certificate** → **CA certificate**, and pick the file. |
| **Firefox** (if it still warns) | Settings → Privacy & Security → Certificates → **View Certificates** → Authorities → **Import**, tick **Trust this CA to identify websites**. |
| **Ubuntu** (Chrome, Chromium) | `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n "LAN Pad" -i ~/Downloads/lanpad-ca.crt` (from `libnss3-tools`), then restart the browser. |

The CA can only vouch for private addresses (such as `192.168.x.x` and
`10.x.x.x`), `localhost` and `.local` names (current browsers and operating
systems enforce this), so it can't be used to impersonate a real website. Keep the data folder private all the same: it holds
the CA's key.

Have your own certificate? Start with `--cert cert.pem --key key.pem`. Need
plain HTTP (for example behind a reverse proxy that does HTTPS)? Start with
`--http`.

### Upgrading from 1.0

- Use **`https://`** in the address from now on. Old `http://` bookmarks stop
  working (the browser shows an empty page or "connection reset").
- Pads and cards locked with a PIN in 1.0 are encrypted the first time someone
  enters their PIN after the upgrade (the PIN is needed to do it). After that,
  each device that had opened such a pad enters its PIN once more. The creator
  of a pad can still rename or delete it as before.

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--port` | `8765` | Port to listen on |
| `--host` | `0.0.0.0` | Address to listen on |
| `--data-dir` | see below | Where cards and files are stored |
| `--max-size` | `1024` | Largest file allowed, in MB |
| `--pin` | none | Join PIN (4 to 8 digits) every device enters once |
| `--no-mdns` | off | Don't announce `lanpad.local` on the network |
| `--no-qr` | off | Don't print a QR code in the terminal |
| `--http` | off | Use plain HTTP instead of HTTPS |
| `--cert`, `--key` | none | Use your own HTTPS certificate and key (PEM files) |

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

## Troubleshooting

**"Site can't be reached" from another device**

1. Check the port is reachable. From the other device run `nc -vz HOST_IP 8765` (macOS, Linux) or `Test-NetConnection HOST_IP -Port 8765` (Windows PowerShell).
2. If that fails, open the port on the **host**:
   - **Windows:** in Terminal (Admin) run
     `New-NetFirewallRule -DisplayName "LAN Pad" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Any`.
     Windows blocks incoming connections on networks marked **Public**, even if you clicked Allow on the first-run prompt.
   - **macOS:** System Settings → Network → Firewall → Options, set Python to **Allow incoming connections**.
   - **Ubuntu:** `sudo ufw allow 8765/tcp`.
3. If the port is reachable but the browser still fails on a **Mac**, give the browser network access: System Settings → Privacy & Security → **Local Network**, turn on your browser, then quit it (Cmd+Q) and reopen. Terminal has this permission already, which is why `nc` works and the browser doesn't.
4. Type the full address with `https://`. Since version 1.1, LAN Pad uses HTTPS unless started with `--http`.

**Devices on different Wi-Fi networks**

LAN Pad works across networks that can reach each other (for example a main and a second router), but `lanpad.local` only works within one network. Use the numbered address instead. If the port can't be opened, an SSH tunnel works too: `ssh -N -L 8765:localhost:8765 you@HOST_IP`, then open `https://localhost:8765`.

**The same device shows up twice under "online"**

Each browser keeps its own device identity, and so does each address. Opening the host as both `localhost` and its LAN address, or in two different browsers, counts as two devices. The online list shows each device's address so you can tell them apart. Devices that go to sleep drop off the list within about a minute.

## Security note

LAN Pad is meant for a trusted home or office network.

- **On the network:** everything goes over HTTPS (TLS), so someone capturing traffic on your network can't read it. Trust the host's certificate on each device (see above) so you also know you're talking to your host.
- **PINs are never stored.** The host keeps only salted scrypt hashes, and after 5 wrong tries in a minute a device has to wait a minute.
- **On disk:** each PIN pad and each locked card has its own random 256-bit key. Its text, file names, file types and files are encrypted with AES-256-GCM. That key is stored only in locked form: unlocking it takes the PIN *and* the host's `secret.key`. Devices that entered the PIN keep a copy of the key sealed by the host, so they don't have to type it again. Public pads are stored as plain text.
- **What stays readable on disk:** pad names, who shared a card and when, the kind of card (text, image or file) and file sizes, since the page needs them before a PIN is entered.
- **Limits:** a PIN is only 4 to 8 digits. Someone who copies the *whole* data folder (database and `secret.key`) can try every 4-digit PIN in minutes, so use 8 digits for anything sensitive, and keep the host account private. Encryption also doesn't hide content from someone who controls the running host.
- Without `--pin`, anyone who can reach the host's address can use the Main pad.
- Changing a pad's PIN signs out every device that joined with the old one. Changing `--pin` makes every device enter the new join PIN.

## Development

```bash
pip install -e '.[test]'
pytest
```

Tests run on Windows, macOS and Ubuntu in GitHub Actions.

## License

MIT
