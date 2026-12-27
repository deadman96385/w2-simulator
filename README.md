# W2 browser simulator

[Open the simulator](https://deadman96385.github.io/w2-simulator/) · [Build and deployment history](https://github.com/deadman96385/w2-simulator/actions/workflows/w2-pages.yml)

Run the postmarketOS W2 shell with a mouse or touchscreen. The browser executes the checkout's Python `Watch` class with Pyodide in a Web Worker. Pillow draws the same 400 × 400 display on a canvas. The web controls forward gestures, buttons and app selections. There is no server-side application.

## Run locally

From the repository root with Python 3.10 or newer, run

```sh
python tools/w2_browser/build.py
python -m http.server 8000 --bind 127.0.0.1 --directory build/w2-browser
```

Open [the local simulator](http://127.0.0.1:8000/). Use HTTP so the browser can load the worker and WebAssembly. The first build downloads pinned Pyodide files, wheels and DejaVu fonts and verifies SHA-256 checksums. Later builds reuse `build/w2-browser-cache`. Rebuild after editing the site or the Python shell. The site is about 16 MB before HTTP compression and loads its dependencies from its own directory.

## Publish to GitHub Pages

The [Publish W2 simulator workflow](.github/workflows/w2-pages.yml) builds the site and runs the Chromium checks on every branch push. Only a successful run on the repository's default branch deploys to Pages. Tag pushes and branch deletions do not build the site.

Choose **Run workflow** on the default branch to redeploy manually. For a fork, select **GitHub Actions** under **Settings → Pages → Build and deployment** first.

The entire static site is in `build/w2-browser`. It uses relative paths and can also be hosted under a subdirectory. The downloadable `watch.zip` includes the watch shell, fonts and dependencies.

## Demo

- Tap the clock for Apps. Swipe sideways through six groups. Select **All apps** in the sidebar to search the registry, including additional pages such as Daily activity, Focus timer and Dice.
- From Home, drag down for Controls, up for Inbox or sideways for widgets. Hold the center for five seconds to customize the face.
- Use the upper side button or **P** for Power, the lower button or **Esc** for Back, and arrow keys for swipes. Automatic dimming is off for presentations.
- Change the face, start the stopwatch, switch panel shapes, or send a test notification and tap its banner. Changing shape returns to Home and keeps the session. Restart or reload clears it.

## Simulate a phone

Choose **W2 Link** or **Gadgetbridge** in the top bar and select **Connect to W2** on the phone. The browser automatically pairs the simulated devices. Use the Watch, Share, Remotes and Files tabs at the bottom of the phone. W2 Link uses the same control requests as the physical client after pairing.

**Open on watch** is optional navigation. Choose **Watch** to return to the controls and keep the connection open. Switching clients, disconnecting or stopping sharing on W2 ends the session.

| Try | Steps |
| --- | --- |
| Launch a watch app | In W2 Link choose **Open an app** and pick one. |
| Edit a face | Choose **Watch settings**, change the accent and select **Apply to watch**. Use the section selector for intervals and other preferences. |
| Live view | Select **Live screen → Start live view** in W2 Link. Opening a private screen such as Inbox ends the preview. |
| Backup or file transfer | Choose **Files → Backup → Receive backup** to receive a copy of demo data. Under **Files → Send files**, select a file and press **Send file** to save it in temporary watch storage. |
| Directions or time | Send a cue under **Share → Turns** or choose **Compare** under **Compare clocks**. The watch opens the corresponding screen. |
| Incoming call or message | Select Gadgetbridge and connect. Edit the sample sender and message. Send an alert, remove it or start and end a call notification. |
| Weather | Choose **3-day forecast** in Gadgetbridge. The simulated watch saves and displays the Portland forecast. |
| Media | Press **Play** in Gadgetbridge. The watch opens the player and follows track changes. Pause or skip from either device. This exchanges metadata and commands only. |

The build adapts the same [W2 Link client](boards/mainline/postmarketos/w2-link.html). The Gadgetbridge panel sends AsteroidOS packets to the watch's own receivers. A local virtual adapter replaces the Bluetooth transport. Android, the Gadgetbridge APK, persistent bonds, background forwarding, W2 Switch, camera and home automation are outside this demo.

## Scope and checks

The demo uses an in-memory filesystem with synthetic contacts, files, weather, activity, battery and motion readings. The mixer and brightness controls affect only the demo. Avoid entering real credentials or personal information. Background tabs can throttle timers. Linux services, X11 tools, network requests from watch apps, hardware sensors, wireless links and audio are unavailable. Font coverage and shaping differ from Linux.

After building, run the following in a Python environment with Playwright. This starts a loopback server under a project subpath, tests the registered apps on both shapes, checks mouse and touch inputs, and fails on console errors or requests outside the site.

```sh
python -m pip install playwright
python -m playwright install chromium
python tools/w2_browser/check.py
```
