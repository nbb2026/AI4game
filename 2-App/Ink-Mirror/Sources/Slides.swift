// The presentation open in PowerPoint: which slide is showing, a PDF of the slides, and turning to a slide.
// PowerPoint is only asked and told to turn slides or write a PDF copy; the presentation itself is never changed.
// AppleScript runs in `osascript` processes, so a busy PowerPoint cannot hold up the ink.

import AppKit

struct Deck: Equatable {
    var source = ""             // full name: the path, or "Presentation1" while it was never saved
    var onDisk = false
    var name = ""
    var saved = false
    var ids: [Int] = []         // slide IDs in order; they stay the same when slides are moved
    var current = 0             // ID of the slide showing
    var show: CGRect?           // the slide show's place on the screen, from the top left of the main screen
}

@MainActor
final class PowerPoint {
    enum News { case none, denied, deck(Deck) }     // none: no presentation is open
    var onNews: ((News) -> Void)?
    private var poller: Process?
    private var wanted = false
    private var pending = ""

    static var installed: Bool { NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.microsoft.Powerpoint") != nil }

    private nonisolated static let watch = """
    on j(l)
      set AppleScript's text item delimiters to ","
      set t to l as text
      set AppleScript's text item delimiters to ""
      return t
    end j
    repeat 1500 times
      set o to "none"
      try
        if application id "com.microsoft.Powerpoint" is running then
          with timeout of 20 seconds
            tell application "Microsoft PowerPoint"
              if (count of presentations) > 0 then
                set p to active presentation
                set t to character id 9
                set c to 0
                set b to ""
                try
                  if (count of slide show windows) > 0 then
                    set w to slide show window of p
                    set c to slide ID of slide of slideshow view of w
                    set b to my j({(left position of w) as integer, (top of w) as integer, (width of w) as integer, (height of w) as integer})
                  end if
                end try
                if b is "" then
                  try
                    set c to slide ID of slide of view of active window
                  end try
                end if
                set o to "deck" & t & (full name of p) & t & ((path of p) is not "") & t & (name of p) & t & (saved of p) & t & c & t & b & t & my j(slide ID of every slide of p)
              end if
            end tell
          end timeout
        end if
      on error e number n
        if n is -1743 then set o to "denied"
      end try
      log o
      delay 0.3
    end repeat
    """

    func start() {
        guard !wanted else { return }
        wanted = true
        launch()
    }

    func stop() {
        wanted = false
        poller?.terminate()
        poller = nil
    }

    private func launch() {
        let p = Process(), err = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-e", Self.watch]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = err           // AppleScript's `log` writes here
        pending = ""
        err.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            DispatchQueue.main.async { MainActor.assumeIsolated { if self.poller === p { self.read(d) } } }
        }
        p.terminationHandler = { _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                MainActor.assumeIsolated { if self.wanted, self.poller === p { self.launch() } }
            }
        }
        poller = p
        do { try p.run() } catch { onNews?(.none) }
    }

    private func read(_ d: Data) {
        pending += String(decoding: d, as: UTF8.self)
        let lines = pending.components(separatedBy: "\n")
        pending = lines.last ?? ""
        guard let line = lines.dropLast().last else { return }      // only the newest matters
        if line == "denied" { onNews?(.denied); return }
        let f = line.components(separatedBy: "\t")
        guard f.count == 8, f[0] == "deck" else { onNews?(.none); return }
        var k = Deck(source: f[1], onDisk: f[2] == "true", name: f[3], saved: f[4] == "true")
        k.current = Int(f[5]) ?? 0
        let b = f[6].split(separator: ",").compactMap { Double($0) }
        if b.count == 4, b[2] > 0, b[3] > 0 { k.show = CGRect(x: b[0], y: b[1], width: b[2], height: b[3]) }
        k.ids = f[7].split(separator: ",").compactMap { Int($0) }
        onNews?(.deck(k))
    }

    private nonisolated static func run(_ script: String, _ args: [String]) -> String? {
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-e", script] + args
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return nil }
        let d = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return p.terminationStatus == 0 ? String(decoding: d, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) : nil
    }

    /// Writes the slides as a PDF. Gives back the IDs of the slides in it, in order (hidden slides are left out).
    nonisolated static func export(_ source: String, to url: URL) async -> [Int]? {
        // PowerPoint may write to a file that is already there without asking the user for access to the folder.
        guard (try? Data().write(to: url)) != nil else { return nil }
        let script = """
        on run a
          with timeout of 180 seconds
            tell application "Microsoft PowerPoint"
              set p to active presentation
              if (full name of p) is not (item 1 of a) then error "another presentation"
              set r to ""
              repeat with i from 1 to count of slides of p
                set h to false
                try
                  set h to hidden of slide show transition of slide i of p
                end try
                set r to r & (slide ID of slide i of p) & ":" & h & ","
              end repeat
              save p in (POSIX file (item 2 of a)) as save as PDF
              return r
            end tell
          end timeout
        end run
        """
        guard let r = run(script, [source, url.path]) else { return nil }
        let all = r.split(separator: ",").compactMap { e -> (Int, Bool)? in
            let q = e.split(separator: ":")
            return q.count == 2 ? Int(q[0]).map { ($0, q[1] == "true") } : nil
        }
        let visible = all.filter { !$0.1 }.map(\.0)
        for _ in 0..<50 {       // the file can arrive a moment after the command returns
            if let n = CGPDFDocument(url as CFURL)?.numberOfPages, n > 0 {
                return n == visible.count ? visible : n == all.count ? all.map(\.0) : nil
            }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        return nil
    }

    /// Turns to slide number `index`. A slide show can only be stepped, which also plays animations on the way.
    nonisolated static func go(to index: Int) {
        let script = """
        on run a
          set n to (item 1 of a) as integer
          with timeout of 10 seconds
            tell application "Microsoft PowerPoint"
              set p to active presentation
              if (count of slide show windows) is 0 then
                go to slide (view of active window) number n
              else
                set v to slideshow view of slide show window of p
                repeat 300 times
                  set c to slide index of slide of v
                  if c is n then exit repeat
                  if c < n then
                    go to next slide v
                  else
                    go to previous slide v
                  end if
                end repeat
              end if
            end tell
          end timeout
        end run
        """
        DispatchQueue.global(qos: .userInitiated).async { _ = run(script, [String(index)]) }
    }
}

/// The PDF behind a notebook of slides, and pictures of its pages for the tablet.
final class SlideImages: @unchecked Sendable {
    let rev: String
    private let doc: CGPDFDocument              // for the main thread
    private let mine: CGPDFDocument             // for `queue`
    private let queue = DispatchQueue(label: "slides", qos: .userInitiated)
    private var done: [Int: (Data, String)] = [:]

    init?(_ url: URL, rev: String) {
        guard let data = try? Data(contentsOf: url) as CFData, let a = CGDataProvider(data: data).flatMap({ CGPDFDocument($0) }),
              let b = CGDataProvider(data: data).flatMap({ CGPDFDocument($0) }) else { return nil }
        doc = a; mine = b; self.rev = rev
    }

    var size: CGSize { doc.page(at: 1)?.getBoxRect(.cropBox).size ?? CGSize(width: 16, height: 9) }
    func page(_ n: Int) -> CGPDFPage? { doc.page(at: n) }

    /// PNG, or JPEG where a photo would make that large. 2560 pixels wide, as many as the tablet has.
    func picture(_ n: Int, _ reply: @escaping @Sendable (Data, String) -> Void) {
        queue.async { [self] in
            if let d = done[n] { reply(d.0, d.1); return }
            guard let p = mine.page(at: n) else { reply(Data(), ""); return }
            let box = p.getBoxRect(.cropBox), w = 2560, h = max(1, Int((2560 * box.height / box.width).rounded()))
            guard let c = Render.bitmap(w, h) else { reply(Data(), ""); return }
            c.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
            c.fill(CGRect(x: 0, y: 0, width: w, height: h))
            c.scaleBy(x: CGFloat(w) / box.width, y: CGFloat(h) / box.height)
            c.translateBy(x: -box.minX, y: -box.minY)
            c.drawPDFPage(p)
            guard let cg = c.makeImage() else { reply(Data(), ""); return }
            let rep = NSBitmapImageRep(cgImage: cg)
            var out = (rep.representation(using: .png, properties: [:]) ?? Data(), "image/png")
            if out.0.count > 1_500_000, let j = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.92]) { out = (j, "image/jpeg") }
            done[n] = out
            reply(out.0, out.1)
        }
    }
}
