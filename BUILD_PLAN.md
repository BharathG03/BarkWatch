# Dog bark detector: build plan

Dec 15, 2026

## Goal and decisions

Build a detector that listens all day, saves one video clip per barking episode, and pushes a notification to your phone with a link to the clip. A pretrained sound classifier does the detection, so version one needs no custom dataset.

Decisions this plan makes (change any of them):

- Develop on the MacBook; run the always-on detector on the separate Windows computer; keep a Raspberry Pi as a later option. The phone is an iPhone.
- Detection uses a pretrained model (YAMNet), not a model trained from scratch.
- One clip per barking episode, never one per bark.
- Clips stored in S3 for 30 days and browsed in a phone app, starting as an installable web app; alerts as push from that app, with ntfy as a fallback.
- Live view comes after clips and notifications work.

## Hardware: laptop or Raspberry Pi

Develop on the MacBook and run the finished detector on the separate Windows computer, left on near the dog with a USB webcam and mic. A Raspberry Pi stays a later option for a smaller, cheaper always-on box, so the code must run on macOS, Windows and Linux without changes.

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| MacBook or Windows laptop | Fastest to build and debug; built-in mic and camera; plenty of CPU | Sleeps or closes; not always on; battery and heat; tied to one room |
| Raspberry Pi 4 or 5 + USB webcam | Always on, silent, cheap; placed where the dog is; handles detection and video encoding | Extra setup (systemd, storage); SD cards wear out under constant writes |
| Raspberry Pi Zero 2 W | Cheapest and smallest; a DIYODE project runs a TensorFlow Lite bark classifier on a Pi Zero | Little headroom for video encoding plus a live stream; consider audio-only |

The detection load is light; video encoding is the heavier part. The Pi 4 has a hardware H.264 encoder and the Pi 5 does not, so on a Pi 5 keep video at 720p and 15 fps, or pick a webcam that outputs H.264 itself so ffmpeg can copy the stream instead of re-encoding. Webcam microphones are often weak and apply automatic gain, so plan on a separate USB microphone near the dog if recall is poor. Write clips to a USB drive or SSD on the Pi, not the SD card.

Running on Windows needs four things the Mac build does not:

- **Camera and mic input:** ffmpeg names devices differently on each system (avfoundation on macOS, dshow on Windows, v4l2 and ALSA on Linux). Put the input in the config file, and add a command that lists available devices.
- **Model runtime:** the LiteRT (TensorFlow Lite) Python package may not ship for Windows. Plan on ONNX Runtime, which runs on macOS, Windows and Raspberry Pi, with YAMNet converted to ONNX; Claude Code should confirm this early in phase 1.
- **Staying on:** run the detector as a Windows service (for example with NSSM) so it starts at boot without anyone signing in; set sleep to Never; set Windows Update active hours so restarts happen when you are home; and point clip storage at a drive with room.
- **Remote access:** install Tailscale on the Windows computer and the iPhone if the app is served from home.

If you later move to a Pi, memory shortages have pushed prices up through 2026: the [Pi 5 2GB is $77.50 and the Pi 4 2GB $67.50](https://www.omgubuntu.co.uk/2026/10/raspberry-pi-2gb-costs-how-much-now/amp), board only. The Pi 4 2GB is the better fit because it has the hardware video encoder the Pi 5 lacks.

## Architecture

One capture process owns the camera and feeds everything else, so detection, clip recording and live view never fight over the device.

```mermaid
flowchart TD
    cam["USB webcam and mic"] --> cap["Capture process (ffmpeg)"]
    cap -->|"16 kHz mono audio"| det["Detector (YAMNet)"]
    cap -->|"short video segments"| buf["Segment buffer (10 s pre-roll)"]
    cap -.->|"phase 5"| live["Live restream"]
    det -->|"combined dog score"| ep["Episode manager"]
    ep -->|"open, extend, close"| clip["Clip writer"]
    buf --> clip
    clip -->|"MP4 and thumbnail"| s3[("Private S3 bucket, 30 days")]
    ep -->|"start and end alerts"| push["Notifier (ntfy, later web push)"]
    ep -->|"episode metadata"| api["App server (FastAPI and SQLite)"]
    s3 -->|"presigned links"| phone["iPhone web app"]
    api -->|"over Tailscale"| phone
    push --> phone
    live -.-> phone
```

*One capture process feeds detection, clips and live view. Dotted lines are added in phase 5.*

The detector reads a 16 kHz audio copy. The same capture writes short video segments that become the pre-roll, and the optional live restream taps the same process.

## Datasets and model

Start with YAMNet, a pretrained network that [predicts 521 audio event classes, including barking](https://www.tensorflow.org/tutorials/audio/transfer_learning_audio), and use public datasets only to test it and, if needed, to fine-tune. YAMNet [expects 16 kHz audio](https://www.mathworks.com/help/audio/ug/audio-event-classification-using-tensorflow-lite-on-raspberry-pi.html), so the capture pipeline should downsample to 16 kHz mono. It scores 0.96 s frames every 0.48 s. Use a combined dog score (the highest of Bark, Dog, Bow-wow, Yip, Howl and Growling) rather than Bark alone, since a real bark often lands in a sibling class.

| Dataset | Size | Use here | Notes |
| --- | --- | --- | --- |
| [AudioSet](https://research.google.com/audioset/dataset/bark.html) "Bark" class | 2,632 clips, 7.3 hours (10 s each) | Largest source of real-world barks; fine-tuning | Labeled YouTube clips; its parent "Dog" class has 13,705 clips including yips, howls and growls |
| [ESC-50](https://github.com/xufuou/ESC-50) | 2,000 clips, 5 s, 50 classes, 40 per class | Quick positive (dog) and negative (49 other classes) test set | Creative Commons Attribution-NonCommercial |
| [UrbanSound8K](https://arxiv.org/pdf/1607.05765) | 8,732 clips, 4 s or shorter, 10 classes | Street-noise negatives plus a dog\_bark class | Ships with 10 predefined folds |
| Your own clips | Grows with use | The most representative data: your dog, room and mic | The detector logs every trigger; a thumbs up or down in the web app labels it |

Build an offline replay harness before touching hardware: feed ESC-50 and UrbanSound8K WAV files through the detector and report precision and recall at several thresholds. Do not benchmark on AudioSet: YAMNet was trained on it, so its scores there look better than real life. AudioSet is also published as YouTube video IDs, so many clips are no longer downloadable. Your own labeled clips then replace public data as the benchmark. Fine-tuning is optional: the TensorFlow tutorial trains a small classification head on YAMNet embeddings.

## Edge cases

Treat barking as episodes, not events: an episode opens on the first confirmed bark, stays open while barking continues, and closes after a stretch of quiet. Continuous barking then produces one episode, split into short segments, with a notification at the start and a summary at the end. The numbers below are starting values to tune against your own clips.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Recording: 4 of last 10 frames above threshold
    Recording --> Closing: 15 s without a bark
    Recording --> Capped: 15 min recorded
    Capped --> Closing: barking stops
    Closing --> Idle: clip joined and uploaded
    note right of Recording
        Prepend 10 s pre-roll
        Each bark restarts the 15 s timer
        Send start push (5 min cooldown)
        Upload each 60 s segment
    end note
    note right of Capped
        Stop recording
        Send one still-barking push
    end note
    note right of Closing
        Send summary push
    end note
```

| Situation | Behavior |
| --- | --- |
| Dog barks nonstop for many minutes | One episode. Stays open while a bark is detected within the last 15 s. Capture writes 60 s segments, and each uploads as it closes, so a power cut loses at most a minute. |
| Episode never ends | Hard cap of 15 min of recording per episode, then one "still barking" notification; recording resumes after the next quiet period. |
| Single yip or a lone bark | Ignored unless 4 of the last 10 YAMNet frames score above threshold on the combined dog score. (The first draft said 2 of 5, but frames overlap, so a single yip passed that test 85% of the time; 4 of 10 rejected every test yip.) |
| First bark missing from the clip | Keep a rolling pre-roll of 10 s from short capture segments and prepend it to the clip. |
| Long episode is awkward to watch | When the episode closes, join its segments into one MP4 with ffmpeg's concat (no re-encode), written with the faststart flag so the phone starts playing before the download finishes. |
| Notification spam | One push at episode start and one at episode end with duration and bark count. The 5 min cooldown applies to start pushes only, so every episode still gets its summary. |
| False positives (TV, neighbor's dog, other loud noise) | Threshold on the combined dog score, optional loudness floor, quiet-hours setting, and a "false alarm" button that stores the clip as a negative example. |
| Detector stops silently | A crashed detector looks the same as a quiet dog. Send a heartbeat every few minutes to a dead-man's-switch service such as Healthchecks.io, which alerts you when it stops, and show "last seen" in the app. |
| Disk fills up | Keep about 3 days of clips locally and 30 days in S3 (lifecycle rule); cap local storage, delete oldest first, and log what was deleted. |
| Power or Wi-Fi loss | Run as a service that restarts on failure; keep recording locally and upload the backlog when the connection returns. |
| Wrong timestamps after reboot | Sync the clock over NTP before the detector starts; store times in UTC and show local time in the app. |
| Privacy | Clips leave the house for S3: private bucket, default encryption at rest, expiring presigned links, and an app that needs sign-in or Tailscale. The mic also records people, so tell guests and check local rules on recording audio. |

## Storage, phone app and notifications

Store every clip in a private S3 bucket for 30 days and browse them in a phone app that starts as an installable web app (PWA) and can send its own alerts. A native app is an optional later step. The web push, ntfy and presigned-link details come from general knowledge and were not checked against current docs, so Claude Code should verify them before building.

- **Storage:** when an episode closes, upload one H.264 MP4 and one JPEG thumbnail to a private S3 bucket (Standard class); during long episodes, segments upload as they close. A lifecycle rule deletes objects after 30 days; the Pi keeps about 3 days locally as a cache. S3 Standard costs about [$0.023 per GB-month](https://upstash.com/blog/aws-s3-pricing-explained-2026) and uploads are free, so roughly 15 GB held is about 35 cents a month. The 15 GB is an estimate from an assumed 720p bitrate; measure it.
- **Credits:** new AWS accounts get [up to $200 in Free Tier credits](https://aws.amazon.com/free) that last up to 6 months; an existing or past AWS account does not qualify. Set an AWS budget alert either way.
- **Phone app, first version:** the gallery as an installable web app. Added to the home screen, it opens full screen with its own icon and no browser bar. Since the phone is an iPhone, web push for home-screen web apps (iOS 16.4 and later) lets the app deliver its own bark alerts; the alerts only work after the app is added to the home screen. Web push needs HTTPS; on the always-on device, `tailscale serve` can provide a certificate.
- **What the app shows:** a scrolling grid of thumbnails, newest first, with time, duration and bark count; filter by day; tap to play; Delete and False alarm buttons; pull to refresh; and the detector's "last seen" status. The Pi writes an index file to S3 after each episode.
- **Native app, optional later:** a React Native (Expo) or SwiftUI app reading the same index. It adds offline caching, a native player and widgets. Keeping it installed on an iPhone needs a paid Apple Developer account; Android can sideload. Worth it only if the web app falls short.
- **Hosting:** the always-on device (the Windows computer now, a Pi later) runs the detector and serves the app, reachable from the iPhone over Tailscale. The device creates short-lived presigned S3 links for playback. While it is off, the app cannot load and the heartbeat alert fires; the clips stay safe in S3. Moving the app to AWS behind a login later is possible without changing the detector.
- **Push fallback:** ntfy delivers to iOS and Android with one HTTP call and needs no HTTPS setup, so use it until web push works. Title "Barking started 2:14 PM" with a tap target that opens that episode in the app; the end message adds duration and bark count.
- **Access control:** private bucket and a dedicated IAM user on the Pi allowed only PutObject, GetObject and DeleteObject on this bucket. Presigned links expire (at most 7 days with IAM user keys), so the app requests fresh links instead of storing old ones.

## Live feed

Do not record around the clock; record per episode, and offer live view as a separate on-demand stream. A live view is moderate work, not hard, and it belongs after clips and notifications work.

- **One owner for the camera.** On Linux a webcam is normally opened by one process at a time, so a single capture process (ffmpeg) should own it and feed the detector, the clip segments and the live stream. Do not let two programs open the device.
- **Live stream:** a restreaming server such as go2rtc or MediaMTX can publish the camera as WebRTC or HLS. The notification links to a live page, and you watch while the dog is still barking.
- **Cost on a Pi:** every extra viewer and the video encoding use CPU. Cap resolution and frame rate (720p at 15 fps is a reasonable start) and test on the actual Pi.
- **Continuous barking:** live view lets you check in without waiting for a segment to close; the 60 s segments and 15 min cap still apply to what is saved.

## Build phases and handoff to Claude Code

Build in six phases, each runnable and testable on its own, so the riskiest piece (detection quality) is proven on the laptop before any Pi work.

1. **Laptop detector.** Capture mic audio at 16 kHz mono, run YAMNet, print the combined dog score. Build the replay harness over ESC-50 and UrbanSound8K and report precision and recall per threshold.
2. **Episode manager and clips.** Implement the open, extend and close logic with pre-roll, 60 s segments and the final faststart MP4. Test with synthetic score streams: one yip, a 10 min barking run, barking with gaps, two episodes close together.
3. **Storage and phone app.** S3 upload with a 30-day lifecycle rule, thumbnails and index file, SQLite metadata, the installable web app with playback, Delete and False alarm, and alerts through ntfy. Test on the phone, including a 15 min episode.
4. **Windows deployment.** Windows service that starts on boot, sleep off, USB mic and webcam, device names in config, retention job, heartbeat to the dead-man's switch. Run a 24 hour soak test.
5. **Web push and live view.** Move alerts into the app with web push, then restream the single capture process and show it in the app.
6. **Tuning.** Review labeled clips, adjust thresholds, and fine-tune a classification head on YAMNet embeddings only if false positives stay too high.
7. **Native app (optional).** Only if the web app falls short.

Suggested stack (change freely): Python 3.11 or newer, ffmpeg, ONNX Runtime with YAMNet converted to ONNX, SQLite, FastAPI for the app's API, boto3 for S3, a plain HTML and JavaScript web app, and one YAML config file for every threshold and path. Put the detector, episode manager, clip writer, uploader and notifier behind small interfaces so each can be tested alone.

Done means: a 10 minute continuous barking test produces one episode, saved as one playable clip, with at most two notifications; a lone yip produces nothing; the clip appears in the phone app within a minute of the episode ending; and stopping the detector triggers an offline alert within 15 minutes.

Settled scope (repo: barkwatch):

- Clips are video with audio.
- One dog, indoors. The likeliest false alarms are the TV, music and doorbells, so test those first; a neighbor's dog matters less.
- iPhone; the app runs on the always-on Windows computer, reached over Tailscale.

### Sources

- [AudioSet Bark class](https://research.google.com/audioset/dataset/bark.html) and [AudioSet dataset overview](https://research.google.com/audioset/dataset/)
- [ESC-50 dataset](https://github.com/xufuou/ESC-50)
- [Features and Kernels for Audio Event Recognition (UrbanSound8K, ESC-50)](https://arxiv.org/pdf/1607.05765)
- [Transfer learning with YAMNet (TensorFlow)](https://www.tensorflow.org/tutorials/audio/transfer_learning_audio)
- [YAMNet on Raspberry Pi (MathWorks)](https://www.mathworks.com/help/audio/ug/audio-event-classification-using-tensorflow-lite-on-raspberry-pi.html)
- [AI audio classifier dog trainer on a Pi Zero (DIYODE)](https://diyodemag.com/projects/ai_audio_classifier_dog_trainer_raspberry_pi_zero_w)
- [AWS Free Tier](https://aws.amazon.com/free) and [Free Tier credits announcement](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan)
- [Amazon S3 pricing explained (Upstash)](https://upstash.com/blog/aws-s3-pricing-explained-2026)
