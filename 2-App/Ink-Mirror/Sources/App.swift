// Ink Mirror: shows what is written on a tablet, stroke by stroke, in a window on the Mac.

import AppKit
import CoreImage
import IOKit.pwr_mgt
import UniformTypeIdentifiers

// MARK: - Page view

@MainActor
final class CanvasView: NSView {
    private(set) var page: Page?
    private var slides: SlideImages?
    private var paper: (key: String, image: CGImage)?   // the slide alone, so that erasing need not draw it again
    var overlay = false                         // only the ink, filling the view: for over a slide show
    private var live: Set<String> = []          // strokes still being written: drawn over the cached page
    private var cache: CGContext?               // the finished strokes at screen resolution
    private var image: CGImage?
    override var isFlipped: Bool { true }
    override init(frame: NSRect) { super.init(frame: frame); clipsToBounds = true }    // else it paints over the toolbar
    required init?(coder: NSCoder) { fatalError() }

    /// Page on the view: scale and origin.
    private var fit: (k: CGFloat, rect: CGRect) {
        guard let p = page else { return (1, .zero) }
        let m: CGFloat = overlay ? 0 : 16, k = max(0.01, min((bounds.width - 2 * m) / p.w, (bounds.height - 2 * m) / p.h))
        let w = p.w * k, h = p.h * k
        return (k, CGRect(x: ((bounds.width - w) / 2).rounded(), y: ((bounds.height - h) / 2).rounded(), width: w, height: h))
    }

    func show(_ p: Page?, _ change: Change, _ s: SlideImages?) {
        let other = p?.id != page?.id || s !== slides
        slides = s
        page = p
        if other { live = [] }
        switch change {
        case .none: if other { rebuild() }
        case .all: rebuild()
        case .live(let id, let from):
            // A stroke that is not new here may be in the cached page already: take it out.
            if live.insert(id).inserted, other || from > 0 { rebuild(); return }
            if let s = p?.strokes.last(where: { $0.id == id }) { invalidate(s, from: from) }
        case .ended(let id):
            guard live.remove(id) != nil, !other else { rebuild(); return }
            if let s = p?.strokes.last(where: { $0.id == id }) {
                if let c = cache { Render.stroke(s, in: c, slide: p?.bg != nil); image = nil } else { rebuild() }
                invalidate(s, from: 0)
            }
        }
    }

    private func invalidate(_ s: Stroke, from: Int) {
        let f = fit
        var r = CGRect.null, wide = 0.0
        for i in max(0, from - 2)..<max(s.count, 1) where i < s.count {
            r = r.union(CGRect(x: s.pts[i * 3], y: s.pts[i * 3 + 1], width: 0.01, height: 0.01))
            wide = max(wide, s.pts[i * 3 + 2])
        }
        guard !r.isNull else { return }
        r = r.insetBy(dx: -wide, dy: -wide)
        setNeedsDisplay(CGRect(x: f.rect.minX + r.minX * f.k, y: f.rect.minY + r.minY * f.k, width: r.width * f.k, height: r.height * f.k)
            .insetBy(dx: -3, dy: -3))
    }

    private func rebuild() {
        cache = nil
        image = nil
        needsDisplay = true
    }

    override func setFrameSize(_ s: NSSize) { super.setFrameSize(s); rebuild() }
    override func viewDidChangeBackingProperties() { super.viewDidChangeBackingProperties(); rebuild() }

    override func draw(_ dirty: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        if overlay { ctx.clear(dirty) } else {
            NSColor.underPageBackgroundColor.setFill()
            dirty.fill()
        }
        guard let p = page else { return }
        let f = fit, scale = window?.backingScaleFactor ?? 2
        if cache == nil {
            let c = Render.bitmap(max(1, Int((f.rect.width * scale).rounded())), max(1, Int((f.rect.height * scale).rounded())))
            c?.translateBy(x: 0, y: CGFloat(c!.height))
            c?.scaleBy(x: f.k * scale, y: -f.k * scale)
            if let c {
                if !overlay { drawPaper(p, c, f.k * scale) }
                for s in p.strokes where !live.contains(s.id) { Render.stroke(s, in: c, slide: p.bg != nil) }
            }
            cache = c
        }
        if image == nil { image = cache?.makeImage() }
        ctx.saveGState()
        ctx.clip(to: f.rect)
        if let image {
            ctx.saveGState()
            ctx.interpolationQuality = .none
            ctx.translateBy(x: f.rect.minX, y: f.rect.maxY)
            ctx.scaleBy(x: 1, y: -1)
            ctx.draw(image, in: CGRect(origin: .zero, size: f.rect.size))
            ctx.restoreGState()
        }
        ctx.translateBy(x: f.rect.minX, y: f.rect.minY)
        ctx.scaleBy(x: f.k, y: f.k)
        for s in p.strokes where live.contains(s.id) { Render.stroke(s, in: ctx, slide: p.bg != nil) }
        ctx.restoreGState()
    }

    private func drawPaper(_ p: Page, _ c: CGContext, _ k: CGFloat) {
        guard let n = p.bg, let slides else { Render.paper(p, in: c, nil); return }
        let key = "\(slides.rev)/\(n)/\(c.width)x\(c.height)"
        if paper?.key != key {
            paper = nil
            if let b = Render.bitmap(c.width, c.height) {
                b.translateBy(x: 0, y: CGFloat(b.height))
                b.scaleBy(x: k, y: -k)
                Render.paper(p, in: b, slides)
                paper = b.makeImage().map { (key, $0) }
            }
        }
        guard let paper else { return }
        c.saveGState()
        c.concatenate(c.ctm.inverted())
        c.draw(paper.image, in: CGRect(x: 0, y: 0, width: c.width, height: c.height))
        c.restoreGState()
    }
}

// MARK: - App

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate, NSMenuItemValidation {
    private var window: NSWindow!
    private let canvas = CanvasView()
    private var server: Server!
    private var book = Book.new()
    private var shown: String?                  // page on the Mac; follows the tablet's
    private let d = UserDefaults.standard
    private let encoder = JSONEncoder(), decoder = JSONDecoder()
    private var savePending = false
    private var activity: NSObjectProtocol?
    private var slides: SlideImages?            // behind the pages of `book`, if it is a presentation
    private let ppt = PowerPoint()
    private var notes: Book?                    // the notebook to go back to; not nil while following PowerPoint
    private var deck: Deck?                     // PowerPoint's last answer
    private var exported: Deck?                 // what the PDF was made from
    private var exporting = false, exportAgain = false, exportedAt = Date.distantPast
    private var hint = ""                       // shown in place of slides
    private var turning: (id: Int, until: Date)?
    private var recent: [String: Book] = [:]    // other notebooks used since the start
    private var overlay: NSPanel?
    private let ink = CanvasView()
    private var following: Bool { notes != nil }
    private var delay: Int?                     // ms there and back, measured by the tablet

    private let status = NSTextField(labelWithString: "")
    private let empty = NSTextField(wrappingLabelWithString: "")
    private let modes = NSSegmentedControl(labels: ["Notes", "PowerPoint"], trackingMode: .selectOne, target: nil, action: nil)
    private var reread: NSButton!
    private let pageLabel = NSTextField(labelWithString: "")
    private var back: NSButton!, forward: NSButton!, pin: NSButton!
    private let connect = NSVisualEffectView()
    private let qr = NSImageView(), address = NSTextField(labelWithString: ""), note = NSTextField(wrappingLabelWithString: "")
    private let openMenu = NSMenu(title: "Open Notebook")
    private var wantsConnect = false            // opened from the menu while a tablet is connected

    func applicationDidFinishLaunching(_ n: Notification) {
        let env = ProcessInfo.processInfo.environment
        if let last = Library.list().first(where: { !$0.hasPrefix("Slides ") }), let b = Library.load(last) { book = b }
        let html = (try? Data(contentsOf: Bundle.main.url(forResource: "index", withExtension: "html") ?? URL(fileURLWithPath: "web/index.html"))) ?? Data("The writing page is missing.".utf8)
        server = Server(port: env["INKMIRROR_PORT"].flatMap(UInt16.init) ?? 8787, key: env["INKMIRROR_KEY"] ?? key(), html: html)
        buildWindow()
        buildMenu()
        server.onPaired = { [weak self] c in self?.paired(c) }
        server.onMessage = { [weak self] c, m in self?.message(c, m) }
        server.onPicture = { [weak self] i, r, reply in
            guard let s = self?.slides, s.rev == r else { reply(Data(), ""); return }
            s.picture(i, reply)
        }
        ppt.onNews = { [weak self] n in self?.news(n) }
        server.onChange = { [weak self] in self?.connectionChanged() }
        server.start()
        show(book.cur ?? book.pages.last?.id, .all)
        connectionChanged()
        // The Mac's address can change (another Wi-Fi).
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.updateConnect() } }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    /// The pairing key: made once, 8 characters that are easy to tell apart (40 bits).
    private func key() -> String {
        if let k = d.string(forKey: "key"), k.count == 8 { return k }
        let letters = Array("abcdefghjkmnpqrstuvwxyz23456789x")
        var g = SystemRandomNumberGenerator()
        let k = String((0..<8).map { _ in letters[Int.random(in: 0..<32, using: &g)] })
        d.set(k, forKey: "key")
        return k
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ n: Notification) { ppt.stop(); Library.save(book, wait: true) }

    // MARK: Tablet

    private func stateMessage() -> Data {
        struct State: Encodable { let t = "state"; let book: String; let pages: [Page]; let cur: String?; let rev: String?; let following: Bool; let hint: String }
        return (try? encoder.encode(State(book: book.id, pages: book.pages, cur: book.cur, rev: slides?.rev, following: following, hint: hint))) ?? Data()
    }

    private func paired(_ c: Client) { server.send(c, stateMessage()) }

    private func message(_ c: Client, _ m: Data) {
        guard let op = try? decoder.decode(Op.self, from: m) else { return }
        if op.t == "rtt" {
            delay = op.i
            updateStatus()
            return
        }
        defer { if let n = op.n { server.send(c, Data("{\"t\":\"ack\",\"n\":\(n)}".utf8)) } }
        if op.t == "follow" { follow(op.i == 1); return }
        if let b = op.b, b != book.id {         // written just before the notebook was changed here
            guard b == (b as NSString).lastPathComponent, var other = recent[b] ?? Library.load(b) else { return }
            if case .none = other.apply(op) { return }
            recent[b] = other
            if notes?.id == b { notes = other }
            Library.save(other)
            return
        }
        let change = book.apply(op)
        server.broadcast(m, except: c)
        if case .none = change { return }
        if op.t == "begin" {        // writing counts as using the Mac, so its screen stays on
            var id = IOPMAssertionID(0)
            IOPMAssertionDeclareUserActivity("Ink Mirror" as CFString, kIOPMUserActiveLocal, &id)
        }
        show(op.page, change)
        scheduleSave()
        if op.t == "show" || op.t == "begin" { turnPowerPoint(to: op.page) }
    }

    private func scheduleSave() {
        guard !savePending else { return }
        savePending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.savePending = false
                Library.save(self.book)
            }
        }
    }

    private func connectionChanged() {
        let on = !server.paired.isEmpty
        if on, activity == nil {
            activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical], reason: "Receiving handwriting")
            wantsConnect = false
        } else if !on, let a = activity { ProcessInfo.processInfo.endActivity(a); activity = nil; delay = nil }
        updateStatus()
        updateConnect()
    }

    // MARK: PowerPoint

    private func follow(_ on: Bool) {
        guard on != following else { return }
        if on {
            guard PowerPoint.installed else { alert("PowerPoint is not installed on this Mac."); return }
            let keep = book
            deck = nil; exported = nil
            hint = "Looking for a presentation in PowerPoint…"
            notes = keep            // first, as `use` tells the tablet about it
            use(Book(id: "PowerPoint", created: Date()))
            ppt.start()
        } else if let n = notes {
            ppt.stop()
            deck = nil
            hint = ""
            notes = nil
            use(n)              // takes a newer copy from `recent` if there is one
        }
        modes.selectedSegment = following ? 1 : 0
        reread.isHidden = !following
        server.broadcast(stateMessage())
        updateConnect()
        updateOverlay()
    }

    private func setHint(_ s: String) {
        guard hint != s else { return }
        hint = s
        show(shown, .none)
        server.broadcast(stateMessage())
    }

    private func news(_ n: PowerPoint.News) {
        guard following else { return }
        switch n {
        case .denied:
            setHint("Ink Mirror may not read PowerPoint yet. On the Mac, allow it in System Settings → Privacy & Security → Automation.")
        case .none:
            deck = nil; exported = nil
            if book.pages.isEmpty { setHint("Open a presentation in PowerPoint on the Mac.") }
            updateOverlay()
        case .deck(let d):
            let before = deck
            deck = d
            if before?.source != d.source {
                bind(d, before)
                export()
            } else if exported?.ids != d.ids || (d.saved && before?.saved == false && d.show == nil) {
                export()
            }
            if before?.current != d.current || before?.source != d.source { followSlide(d.current) }
            if before?.show != d.show { updateOverlay() }
        }
    }

    /// Opens the notebook with this presentation's ink.
    private func bind(_ d: Deck, _ before: Deck?) {
        var index = d_index
        // A presentation never saved is only called "Presentation1", so it counts for this run of PowerPoint.
        let run = "#\(NSRunningApplication.runningApplications(withBundleIdentifier: "com.microsoft.Powerpoint").first?.processIdentifier ?? 0) "
        var id = index[d.onDisk ? d.source : run + d.source]
        // Saved for the first time: the same presentation under its new name.
        if id == nil, d.onDisk, let b = before, !b.onDisk, b.ids == d.ids { id = index[run + b.source] }
        if id == nil || (!Library.exists(id!) && recent[id!] == nil) {
            let clean = (d.name as NSString).deletingPathExtension.components(separatedBy: CharacterSet(charactersIn: "/:\\\0")).joined(separator: "-")
            let base = "Slides " + clean.prefix(80)
            var k = 1
            id = base
            while Library.exists(id!) || recent[id!] != nil { k += 1; id = "\(base) \(k)" }
        }
        index = index.filter { !$0.key.hasPrefix("#") || $0.key.hasPrefix(run) }
        index[d.onDisk ? d.source : run + d.source] = id
        self.d.set(index, forKey: "slides")
        exported = nil
        if book.id != id! {
            hint = "Reading the slides…"
            use(recent[id!] ?? Library.load(id!) ?? Book(id: id!, created: Date()))
        }
    }
    private var d_index: [String: String] { d.dictionary(forKey: "slides") as? [String: String] ?? [:] }

    private func export() {
        guard let want = deck, !want.ids.isEmpty else { return }
        if exporting { exportAgain = true; return }
        let wait = 3 - Date().timeIntervalSince(exportedAt)     // not on every keystroke of an autosaving presentation
        if exported != nil, wait > 0 {
            guard !exportAgain else { return }
            exportAgain = true
            DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
                MainActor.assumeIsolated { if let self, self.exportAgain, !self.exporting { self.exportAgain = false; self.export() } }
            }
            return
        }
        exporting = true
        exportAgain = false
        let id = book.id, tmp = Library.slides("new")
        Task {
            let ids = await PowerPoint.export(want.source, to: tmp)
            exporting = false
            exportedAt = Date()
            if following, book.id == id, deck?.source == want.source {
                if let ids, !ids.isEmpty {
                    exported = want
                    let to = Library.slides(id)
                    try? FileManager.default.removeItem(at: to)
                    try? FileManager.default.moveItem(at: tmp, to: to)
                    let rev = String(Int(Date().timeIntervalSince1970 * 1000), radix: 36)
                    slides = SlideImages(to, rev: rev)
                    let size = slides?.size ?? CGSize(width: 16, height: 9)
                    book.setSlides(ids, w: size.width, h: size.height, rev: rev)
                    hint = ""
                    let at = "s\(deck?.current ?? 0)"
                    if book.pages.contains(where: { $0.id == at }) { book.cur = at }
                    show(book.cur, .all)
                    Library.save(book)
                    server.broadcast(stateMessage())
                    updateConnect()
                    updateOverlay()
                } else if book.pages.isEmpty { setHint("The slides could not be read. Is a window open in PowerPoint?") }
            }
            if exportAgain || (following && deck?.source != exported?.source && ids == nil) {
                exportAgain = false
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                export()
            }
        }
    }

    /// PowerPoint turned to another slide.
    private func followSlide(_ id: Int) {
        if let t = turning {            // on its way to where the tablet sent it
            if t.id == id || Date() > t.until { turning = nil } else { return }
        }
        let page = "s\(id)"
        guard page != book.cur || page != shown, book.pages.contains(where: { $0.id == page }) else { return }
        book.cur = page
        show(page, .all)
        server.broadcast(Data("{\"t\":\"show\",\"page\":\"\(page)\"}".utf8))
    }

    private func turnPowerPoint(to page: String?) {
        guard following, let d = deck, let id = page.flatMap({ Int($0.dropFirst()) }), id != (turning?.id ?? d.current),
              let i = d.ids.firstIndex(of: id) else { return }
        turning = (id, Date().addingTimeInterval(3))
        PowerPoint.go(to: i + 1)
    }

    /// The ink over a running slide show: a see-through window that lets clicks through.
    private func updateOverlay() {
        guard following, let d = deck, var r = d.show, let main = NSScreen.screens.first, let size = slides?.size else { overlay?.orderOut(nil); return }
        // On a screen with a camera notch PowerPoint centres the slide in the part below it.
        if let s = NSScreen.screens.first(where: { abs($0.frame.minX - r.minX) < 2 && abs($0.frame.width - r.width) < 2 && abs(main.frame.maxY - $0.frame.maxY - r.minY) < 2 && abs($0.frame.height - r.height) < 2 }),
           s.safeAreaInsets.top > 0 {
            r.origin.y += s.safeAreaInsets.top
            r.size.height -= s.safeAreaInsets.top
        }
        let k = min(r.width / size.width, r.height / size.height), w = size.width * k, h = size.height * k
        let f = NSRect(x: r.midX - w / 2, y: main.frame.maxY - r.midY - h / 2, width: w, height: h)
        let o = overlay ?? {
            let p = NSPanel(contentRect: f, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = false
            p.ignoresMouseEvents = true
            p.hidesOnDeactivate = false
            p.level = .screenSaver
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            ink.overlay = true
            p.contentView = ink
            overlay = p
            return p
        }()
        if o.frame != f { o.setFrame(f, display: true) }
        o.orderFrontRegardless()
    }

    // MARK: Window

    private func show(_ id: String?, _ change: Change) {
        shown = id ?? book.pages.last?.id
        let page = book.pages.first { $0.id == shown }
        canvas.show(page, change, slides)
        ink.show(page, change, slides)
        empty.stringValue = page == nil ? hint : ""
        let i = book.pages.firstIndex { $0.id == shown }
        pageLabel.stringValue = i.map { "\($0 + 1) / \(book.pages.count)" } ?? ""
        back.isEnabled = (i ?? 0) > 0
        forward.isEnabled = i.map { $0 < book.pages.count - 1 } ?? false
        window.subtitle = following && book.pages.isEmpty ? "PowerPoint" : book.id
    }

    private func updateStatus() {
        let on = server.paired
        let s = NSMutableAttributedString(string: "● ", attributes: [.foregroundColor: on.isEmpty ? NSColor.systemGray : .systemGreen])
        let text = on.isEmpty ? "No tablet" : (on.count == 1 ? "\(on[0].name) connected" : "\(on.count) devices connected") + (delay.map { " · \($0) ms" } ?? "")
        s.append(NSAttributedString(string: text, attributes: [.foregroundColor: NSColor.secondaryLabelColor]))
        status.attributedStringValue = s
        status.toolTip = "Time for a stroke to reach the Mac and be confirmed on the tablet"
    }

    private func updateConnect() {
        connect.isHidden = !(server.paired.isEmpty && ((book.isEmpty && !following) || wantsConnect) || wantsConnect)
        guard !connect.isHidden else { return }
        if let e = server.error { address.stringValue = e; qr.image = nil; note.stringValue = ""; return }
        let list = Server.addresses()
        guard let ip = list.first else { address.stringValue = "This Mac is not on a network"; qr.image = nil; note.stringValue = "Join the same Wi-Fi as the tablet."; return }
        let url = "http://\(ip):\(server.port)/#\(server.key)"
        guard address.stringValue != url else { return }
        address.stringValue = url
        note.stringValue = "With the tablet on the same Wi-Fi as this Mac, scan the code with its camera, or type the address in its browser."
        let f = CIFilter(name: "CIQRCodeGenerator")!
        f.setValue(Data(url.utf8), forKey: "inputMessage")
        f.setValue("M", forKey: "inputCorrectionLevel")
        if let out = f.outputImage?.transformed(by: CGAffineTransform(scaleX: 12, y: 12)), let cg = CIContext().createCGImage(out, from: out.extent) {
            qr.image = NSImage(cgImage: cg, size: NSSize(width: 220, height: 220))
        }
    }

    private func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 690), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Ink Mirror"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 520, height: 420)
        window.collectionBehavior = [.fullScreenPrimary]
        window.center()
        window.setFrameAutosaveName("Main")

        func button(_ symbol: String, _ tip: String, _ action: Selector) -> NSButton {
            let b = NSButton(image: NSImage(systemSymbolName: symbol, accessibilityDescription: tip)!, target: self, action: action)
            b.isBordered = false
            b.toolTip = tip
            return b
        }
        back = button("chevron.left", "Previous page", #selector(previousPage))
        forward = button("chevron.right", "Next page", #selector(nextPage))
        pin = button("pin", "Keep the window on top", #selector(togglePin))
        pageLabel.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
        pageLabel.alignment = .center
        pageLabel.widthAnchor.constraint(greaterThanOrEqualToConstant: 44).isActive = true
        status.font = .systemFont(ofSize: 12)
        modes.selectedSegment = 0
        modes.target = self
        modes.action = #selector(pickMode)
        modes.toolTip = "Write on blank pages, or on the presentation open in PowerPoint"
        reread = button("arrow.clockwise", "Read the slides from PowerPoint again", #selector(rereadSlides))
        reread.isHidden = true
        empty.alignment = .center
        empty.textColor = .secondaryLabelColor
        empty.font = .systemFont(ofSize: 15)
        let bar = NSStackView(views: [modes, reread, status, NSView(), back, pageLabel, forward, NSView(), pin,
                                      button("qrcode", "Connect a tablet", #selector(toggleConnect)),
                                      button("square.and.arrow.up", "Export as PDF", #selector(exportPDF))])
        bar.spacing = 12
        bar.edgeInsets = NSEdgeInsets(top: 0, left: 16, bottom: 0, right: 16)
        let gaps = bar.views.filter { type(of: $0) == NSView.self }
        gaps[0].widthAnchor.constraint(equalTo: gaps[1].widthAnchor).isActive = true

        qr.wantsLayer = true
        qr.layer?.backgroundColor = .white
        qr.layer?.magnificationFilter = .nearest
        address.font = .monospacedSystemFont(ofSize: 15, weight: .medium)
        address.isSelectable = true
        note.alignment = .center
        note.textColor = .secondaryLabelColor
        let title = NSTextField(labelWithString: "Connect your tablet")
        title.font = .systemFont(ofSize: 20, weight: .semibold)
        let box = NSStackView(views: [title, qr, address, note])
        box.orientation = .vertical
        box.spacing = 14
        connect.material = .popover
        connect.state = .active
        connect.wantsLayer = true
        connect.layer?.cornerRadius = 16
        connect.addSubview(box)

        let root = NSView()
        window.contentView = root
        for v in [bar, canvas, empty, connect] as [NSView] { v.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(v) }
        box.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo: root.topAnchor), bar.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            bar.trailingAnchor.constraint(equalTo: root.trailingAnchor), bar.heightAnchor.constraint(equalToConstant: 36),
            canvas.topAnchor.constraint(equalTo: bar.bottomAnchor), canvas.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            canvas.trailingAnchor.constraint(equalTo: root.trailingAnchor), canvas.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            empty.centerXAnchor.constraint(equalTo: canvas.centerXAnchor), empty.centerYAnchor.constraint(equalTo: canvas.centerYAnchor),
            empty.widthAnchor.constraint(lessThanOrEqualToConstant: 420),
            connect.centerXAnchor.constraint(equalTo: canvas.centerXAnchor), connect.centerYAnchor.constraint(equalTo: canvas.centerYAnchor),
            box.topAnchor.constraint(equalTo: connect.topAnchor, constant: 22), box.bottomAnchor.constraint(equalTo: connect.bottomAnchor, constant: -22),
            box.leadingAnchor.constraint(equalTo: connect.leadingAnchor, constant: 28), box.trailingAnchor.constraint(equalTo: connect.trailingAnchor, constant: -28),
            qr.widthAnchor.constraint(equalToConstant: 220), qr.heightAnchor.constraint(equalToConstant: 220),
            note.widthAnchor.constraint(equalToConstant: 340),
        ])
    }

    // MARK: Menu

    private func buildMenu() {
        let main = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) {
            let m = NSMenu(title: title), i = NSMenuItem()
            items.forEach(m.addItem)
            i.submenu = m
            main.addItem(i)
        }
        func item(_ title: String, _ action: Selector?, _ key: String = "", _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            i.target = target
            return i
        }
        menu("Ink Mirror", [item("About Ink Mirror", #selector(NSApplication.orderFrontStandardAboutPanel(_:))), .separator(),
                            item("Hide Ink Mirror", #selector(NSApplication.hide(_:)), "h"), .separator(),
                            item("Quit Ink Mirror", #selector(NSApplication.terminate(_:)), "q")])
        let open = NSMenuItem(title: "Open Notebook", action: nil, keyEquivalent: "")
        openMenu.delegate = self
        open.submenu = openMenu
        menu("File", [item("New Notebook", #selector(newBook), "n", target: self), open,
                      item("Write on PowerPoint Slides", #selector(toggleFollow), "p", [.command, .shift], target: self), .separator(),
                      item("Export as PDF…", #selector(exportPDF), "e", target: self), .separator(),
                      item("Close", #selector(NSWindow.performClose(_:)), "w")])
        menu("Edit", [item("Copy Page as Image", #selector(copyPage), "c", target: self)])
        menu("View", [item("Previous Page", #selector(previousPage), "\u{F702}", [], target: self),
                      item("Next Page", #selector(nextPage), "\u{F703}", [], target: self), .separator(),
                      item("Connect Tablet…", #selector(toggleConnect), "k", target: self),
                      item("Keep on Top", #selector(togglePin), "t", target: self),
                      item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])])
        NSApp.mainMenu = main
    }

    func menuNeedsUpdate(_ m: NSMenu) {
        m.removeAllItems()
        for id in Library.list().prefix(30) {
            let i = NSMenuItem(title: id, action: #selector(openBook(_:)), keyEquivalent: "")
            i.target = self
            i.state = id == book.id ? .on : .off
            m.addItem(i)
        }
        if m.items.isEmpty { m.addItem(NSMenuItem(title: "No saved notebooks", action: nil, keyEquivalent: "")) }
    }

    func validateMenuItem(_ i: NSMenuItem) -> Bool {
        switch i.action {
        case #selector(previousPage): return back.isEnabled
        case #selector(nextPage): return forward.isEnabled
        case #selector(copyPage): return canvas.page != nil
        case #selector(exportPDF): return !book.isEmpty || slides != nil
        case #selector(newBook): return following || !book.isEmpty
        case #selector(toggleFollow): i.state = following ? .on : .off; return true
        case #selector(togglePin): i.state = window.level == .floating ? .on : .off; return true
        default: return true
        }
    }

    private func use(_ b: Book) {
        Library.save(book)
        recent[book.id] = book
        book = recent[b.id] ?? b
        slides = book.rev.flatMap { SlideImages(Library.slides(book.id), rev: $0) }
        let b = book
        show(b.cur ?? b.pages.last?.id, .all)
        server.broadcast(stateMessage())
        updateConnect()
    }
    @objc private func pickMode() { follow(modes.selectedSegment == 1); modes.selectedSegment = following ? 1 : 0 }
    @objc private func toggleFollow() { follow(!following) }
    @objc private func rereadSlides() { exportedAt = .distantPast; export() }
    @objc private func newBook() { follow(false); use(.new()) }
    @objc private func openBook(_ i: NSMenuItem) {
        guard i.title != book.id else { return }
        follow(false)
        Library.save(book, wait: true)
        if let b = Library.load(i.title) { use(b) } else { alert("This notebook could not be opened.") }
    }
    private func step(_ n: Int) {
        guard let i = book.pages.firstIndex(where: { $0.id == shown }), book.pages.indices.contains(i + n) else { return }
        show(book.pages[i + n].id, .all)
        if following {                  // here the slides move together everywhere
            book.cur = shown
            server.broadcast(Data("{\"t\":\"show\",\"page\":\"\(shown!)\"}".utf8))
            turnPowerPoint(to: shown)
        }
    }
    @objc private func previousPage() { step(-1) }
    @objc private func nextPage() { step(1) }
    @objc private func toggleConnect() { wantsConnect = connect.isHidden; updateConnect() }
    @objc private func togglePin() {
        let on = window.level != .floating
        window.level = on ? .floating : .normal
        pin.image = NSImage(systemSymbolName: on ? "pin.fill" : "pin", accessibilityDescription: "Keep the window on top")
    }
    @objc private func copyPage() {
        guard let p = canvas.page, let cg = Render.image(p, width: 2400, slides) else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.writeObjects([NSImage(cgImage: cg, size: NSSize(width: 1000, height: 1000 * CGFloat(cg.height) / CGFloat(cg.width)))])
    }
    @objc private func exportPDF() {
        guard let data = Render.pdf(book, slides) else { alert("There is nothing to export yet."); return }
        let p = NSSavePanel()
        p.allowedContentTypes = [.pdf]
        p.nameFieldStringValue = slides == nil ? "Notes \(book.id).pdf" : "\(book.id.dropFirst(7)) with notes.pdf"
        p.beginSheetModal(for: window) { r in
            guard r == .OK, let u = p.url else { return }
            do { try data.write(to: u) } catch { MainActor.assumeIsolated { self.alert(error.localizedDescription) } }
        }
    }
    private func alert(_ s: String) {
        let a = NSAlert()
        a.messageText = s
        a.beginSheetModal(for: window)
    }
}

@main
struct Main {
    @MainActor static func main() {
        // --pdf notebook.json out.pdf: export without opening a window
        let a = CommandLine.arguments
        if a.count == 4, a[1] == "--pdf" {
            guard let b = (try? Data(contentsOf: URL(fileURLWithPath: a[2]))).flatMap({ try? JSONDecoder().decode(Book.self, from: $0) }),
                  let pdf = Render.pdf(b, b.rev.flatMap { SlideImages(Library.slides(b.id), rev: $0) }), (try? pdf.write(to: URL(fileURLWithPath: a[3]))) != nil else { print("Nothing exported"); exit(1) }
            return
        }
        let app = NSApplication.shared, delegate = AppDelegate()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
