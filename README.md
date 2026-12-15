# BarkWatch

Listens for the dog all day, saves one video clip per barking episode, and sends
an alert to your phone. See [BUILD_PLAN.md](BUILD_PLAN.md) for the design.

## Try it on a Mac

Needs Python 3.11 or newer. ffmpeg is included. If the project is in a folder
synced by iCloud, keep the Python environment outside it, as here:

```sh
python3 -m venv ~/.venvs/barkwatch
source ~/.venvs/barkwatch/bin/activate
pip install -e ".[dev]"

cp config.example.yaml config.yaml
barkwatch devices                 # find your camera and microphone
barkwatch -c config.yaml run      # then open http://localhost:8321
```

macOS asks for camera and microphone access the first time. Play a barking video
near the laptop to test. Stop with Ctrl+C; an open clip is saved first.

## Run it on the Windows computer

1. Install Python and NSSM: `winget install Python.Python.3.13 NSSM.NSSM`
2. Clone this repo. Copy `config.example.yaml` to `config.yaml`, then set
   `data_dir` to a full path such as `C:/BarkWatch`.
3. In PowerShell, in the project folder:
   ```powershell
   py -3 -m venv .venv
   .venv\Scripts\pip install .
   .venv\Scripts\barkwatch devices
   .venv\Scripts\barkwatch -c config.yaml run
   ```
   Put the device names in `config.yaml` and check that it records.
4. From an administrator PowerShell, install the service that starts at boot:
   `powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1`
5. Set Windows Update active hours so restarts happen when you are home.

## Put it on the iPhone

1. Install Tailscale on the computer and the iPhone, with the same account.
2. On the computer, run `tailscale serve --bg 8321`. It prints an `https://` address.
3. Put that address in `notify.app_url` and restart BarkWatch.
4. Open the address in Safari, choose Share, then Add to Home Screen.
5. Open BarkWatch from the home screen and tap **Turn alerts on**.
6. Check with `barkwatch -c config.yaml test-alert`.

The app has no sign-in. It listens on the computer itself only, so Tailscale
decides who can reach it. Do not use `tailscale funnel`, which makes it public.

## Keep clips in S3 (optional)

Set `storage.bucket` and `storage.region`, then run
`barkwatch -c config.yaml setup-s3` once with an AWS profile that can create
buckets. It makes a private bucket that deletes clips after 30 days, and prints
the minimal policy for the separate AWS user the detector should run as.

## Know when it stops

A crashed detector looks like a quiet dog. Create a check at Healthchecks.io with
a 5 minute period and 5 minute grace time, and put its address in
`notify.heartbeat_url`.

## Accuracy

`barkwatch replay esc50 PATH` measures the detector on
[ESC-50](https://github.com/karolpiczak/ESC-50): 40 dog clips and 1,960 others.

| Rule at threshold 0.5 | Dog clips caught | False alarms |
| --- | --- | --- |
| 2 of 5 frames (first draft) | 97.5% | 11 |
| 4 of 10 frames (current) | 80% | 0 |

The current rule ignores lone barks on purpose, and some of the clips contain
just one. In a separate test with three or more barks it triggered 92 to 95% of
the time.

Press **False alarm** on wrong clips; their sound is kept in
`data_dir/labeled/false_alarm`. Copy sounds of real barking to `labeled/bark`,
and `barkwatch replay labeled PATH` measures your own dog and room.

## Different from the plan

- Episodes need 4 of 10 barking frames, not 2 of 5, so that one yip is ignored.
- Live view plays the capture's own segments as HLS. There is no restreaming
  server; the picture is several seconds behind.

## Not tested yet

- A real camera and microphone, and a real dog.
- The Windows service. The test suite passes on Windows, but `install-windows.ps1`
  has never been run, and some webcams do not work from a service. If yours does
  not, start BarkWatch from Task Scheduler at sign-in instead.
- A real S3 bucket, iPhone alerts and Tailscale. The tests use stand-ins.
- The UrbanSound8K benchmark and a 24 hour run.

## Development

`pytest` runs the tests, and `ruff check . && ruff format .` checks the style.
