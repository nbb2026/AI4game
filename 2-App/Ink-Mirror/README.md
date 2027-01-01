# Ink Mirror

Write on a tablet and see it on the Mac as you write: the same strokes, colours and layout, never turned into typed text.

The Mac app serves a writing page on the local network. The tablet opens it in its browser, so nothing is installed there. Every few points of a stroke are sent over Wi-Fi as you draw them (position and pen pressure, not a picture), so the Mac draws real strokes that stay sharp at any size.

## Download

1. Download [**Ink-Mirror.dmg**](https://github.com/nbb2026/AI4game/releases/latest/download/Ink-Mirror.dmg) and open it.
2. Drag **Ink Mirror** onto the Applications folder.
3. Open it from Applications. The app is not notarized by Apple, so macOS blocks it the first time: open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. You do this once per version.

Universal app (Apple Silicon and Intel), macOS 14 Sonoma or later. Nothing else has to be installed. Writing on slides needs Microsoft PowerPoint for Mac.

To build it yourself, run `./build.sh` (needs only the Xcode Command Line Tools); it installs to `~/Applications`.

## Use

1. Open Ink Mirror. If macOS asks whether it may accept incoming connections, click Allow.
2. With the tablet on the same Wi-Fi, scan the code in the window with its camera, or type the address in its browser.
3. Write. The ⛶ button hides the browser's bars.

**Tablet:** pen (width follows the pressure), highlighter, eraser (removes whole strokes), colours, three widths, undo/redo, clear, pages. Once a pen has been used, fingers and palm are ignored; the hand button lets fingers draw again.

**Mac:** ←/→ turn pages (the next stroke jumps back to the page you write on), ⌘T keeps the window on top, ⌘E exports a PDF with vector strokes, ⌘C copies the page as an image, ⌘N starts a new notebook and keeps the old one under File → Open Notebook. ⌘K shows the code again.

## Writing on PowerPoint slides

Open a presentation in PowerPoint, then choose **PowerPoint** at the top left of the Mac window, or tap the slide button on the tablet. The first time, macOS asks whether Ink Mirror may control PowerPoint: click OK.

- The tablet shows the slide PowerPoint is on, and turning it on either side turns it on the other.
- The ink shows in the Ink Mirror window, and on top of the slides while a slide show runs in PowerPoint.
- Every slide keeps its own ink, also when slides are moved or the presentation is opened again later.
- ⌘E exports the slides with the ink as a PDF. The presentation file itself is never changed.
- The slides are read again when you save, add, delete or move slides, or click ↻. Other edits show after the next save.
- Slides are still pictures: animations and videos do not play on the tablet. Hidden slides are left out.

## Good to know

- If the Wi-Fi drops, keep writing: the page keeps the strokes and sends them when it is back. Don't close or reload the page before that.
- It shows what is written on this page, not in Huawei Notes or other apps.
- A copy of the slides (PDF) is kept with their ink in the folder below, in `Slides`.
- The address contains a key, and a device without it is refused. The connection itself is not encrypted, so use it on a network you trust.
- Notebooks are saved on the Mac in `~/Library/Application Support/Ink Mirror`. Nothing goes to the internet.
- The time beside the connection status is how long a stroke takes to reach the Mac and be confirmed.

## Code

`Sources/Server.swift` web server and WebSocket · `Sources/Model.swift` notebook and the changes sent · `Sources/Render.swift` drawing and PDF · `Sources/Slides.swift` PowerPoint · `Sources/App.swift` window and menus · `web/index.html` the tablet's page. Tests can set `INKMIRROR_DATA`, `INKMIRROR_PORT` and `INKMIRROR_KEY`.
