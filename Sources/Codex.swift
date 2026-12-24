// Codex widget: how much of the Codex plan limits is left: the 5-hour window and the weekly one, each with the
// time until it resets. The numbers come from OpenAI's own Codex command-line tool (`codex app-server`, request
// `account/rateLimits/read`), which uses its own login; this app never reads that login. Every 5 minutes, and
// when a window resets. The tool is the one inside the ChatGPT app, or a separately installed `codex`.

import SwiftUI
import AppKit

@MainActor
final class CodexStore: ObservableObject {
    static let shared = CodexStore()
    @Published var limits: [LimitInfo] = []
    @Published var fetched: Date?
    @Published var busy = false
    @Published var error: String?
    var frames: [String: CGRect] = [:]    // the refresh button, for click hit-testing
    private var timer: Timer?
    private var lastTry = Date.distantPast
    private let d = UserDefaults.standard

    init() {
        if let data = d.data(forKey: "codex.last"), let l = Self.parse(data) {
            limits = l
            fetched = d.object(forKey: "codex.lastAt") as? Date
        }
        timer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
        refresh()
    }

    private func tick() {
        let age = Date().timeIntervalSince(lastTry)
        let reset = limits.contains { ($0.resetsAt ?? .distantFuture) <= Date() }   // a window has just started over
        if age >= 300 || (reset && age >= 60) { refresh() }
    }

    func refresh() {
        guard !busy else { return }
        busy = true
        lastTry = Date()
        DispatchQueue.global(qos: .utility).async {
            let r = Self.query()
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    self.busy = false
                    switch r {
                    case .success(let data):
                        guard let l = Self.parse(data) else { self.fail("No limits reported"); return }
                        self.limits = l
                        self.fetched = Date()
                        self.error = nil
                        self.d.set(data, forKey: "codex.last")
                        self.d.set(self.fetched, forKey: "codex.lastAt")
                    case .failure(let msg): self.fail(msg)
                    }
                }
            }
        }
    }

    private func fail(_ msg: String) {
        if error != msg { Store.log("codex: \(msg)") }
        error = msg
    }

    nonisolated static var cli: String? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return ["/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
                "/Applications/Codex.app/Contents/Resources/codex",
                home + "/.local/bin/codex", "/opt/homebrew/bin/codex", "/usr/local/bin/codex"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    /// Starts `codex app-server`, asks for the rate limits and stops it again. Returns only the two windows
    /// (the reply also has account details, which are not kept).
    nonisolated static func query() -> Result<Data, String> {
        guard let cli else { return .failure("Codex not found") }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: cli)
        p.arguments = ["app-server"]
        p.currentDirectoryURL = FileManager.default.temporaryDirectory
        let stdin = Pipe(), stdout = Pipe()
        p.standardInput = stdin
        p.standardOutput = stdout
        p.standardError = FileHandle.nullDevice
        let input = stdin.fileHandleForWriting
        _ = fcntl(input.fileDescriptor, F_SETNOSIGPIPE, 1)      // a tool that quits early must not take the app down
        do { try p.run() } catch { return .failure("Could not start Codex") }
        let killer = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 30, execute: killer)
        defer {
            killer.cancel()
            try? input.close()
            if p.isRunning { p.terminate() }
        }
        func send(_ s: String) { try? input.write(contentsOf: Data((s + "\n").utf8)) }
        send(#"{"id":1,"method":"initialize","params":{"clientInfo":{"name":"desktop-widget","version":"1.0"}}}"#)
        var buffer = Data()
        while true {
            let chunk = stdout.fileHandleForReading.availableData
            if chunk.isEmpty { return .failure("Codex did not answer") }
            buffer.append(chunk)
            while let nl = buffer.firstIndex(of: 0x0A) {
                let line = Data(buffer[buffer.startIndex..<nl])
                buffer = Data(buffer[buffer.index(after: nl)...])
                guard let j = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                      let id = j["id"] as? Int, j["method"] == nil else { continue }
                if id == 1 {
                    send(#"{"method":"initialized"}"#)
                    send(#"{"id":2,"method":"account/rateLimits/read"}"#)
                } else if id == 2 {
                    if let e = j["error"] as? [String: Any] {
                        let m = (e["message"] as? String ?? "").lowercased()
                        let login = m.contains("auth") || m.contains("log in") || m.contains("login")
                        return .failure(login ? "Sign in to Codex" : "Usage unavailable")
                    }
                    guard let r = (j["result"] as? [String: Any])?["rateLimits"] as? [String: Any] else {
                        return .failure("No limits reported")
                    }
                    let keep = r.filter { ($0.key == "primary" || $0.key == "secondary") && $0.value is [String: Any] }
                    guard let data = try? JSONSerialization.data(withJSONObject: keep) else { return .failure("No limits reported") }
                    return .success(data)
                }
            }
        }
    }

    nonisolated static func parse(_ data: Data) -> [LimitInfo]? {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        let out = ["primary", "secondary"].compactMap { key -> LimitInfo? in
            guard let w = o[key] as? [String: Any], let pct = (w["usedPercent"] as? NSNumber)?.doubleValue else { return nil }
            let mins = (w["windowDurationMins"] as? NSNumber)?.intValue ?? 0
            let resets = (w["resetsAt"] as? NSNumber).map { Date(timeIntervalSince1970: $0.doubleValue) }
            switch mins {
            case 300: return LimitInfo(id: "five_hour", utilization: pct, resetsAt: resets)
            case 10080: return LimitInfo(id: "seven_day", utilization: pct, resetsAt: resets)
            default:
                let name = mins >= 1440 ? "\(mins / 1440)-day" : mins >= 60 ? "\(mins / 60)-hour" : "Limit"
                return LimitInfo(id: "codex:" + key, utilization: pct, resetsAt: resets, label: name)
            }
        }
        return out.isEmpty ? nil : out
    }
}

// MARK: - View

// One grid cell: 164×164 card, inset 8pt in a 180×180 window.
struct CodexWidgetView: View {
    @ObservedObject var store: CodexStore

    var body: some View {
        TimelineView(.periodic(from: .now, by: 20)) { ctx in
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 5) {
                    Image(systemName: "chevron.left.forwardslash.chevron.right")
                        .font(.system(size: 11, weight: .bold)).foregroundStyle(Color(red: 0.06, green: 0.64, blue: 0.5))
                    Text("Codex").font(.system(size: 14, weight: .bold)).fixedSize()
                    Spacer(minLength: 0)
                    RefreshChip(showsLabel: false, busy: store.busy)
                }
                Spacer(minLength: 0)
                if store.limits.isEmpty {
                    Text(store.error ?? "Loading usage…").font(.system(size: 10))
                        .foregroundStyle(store.error == nil ? Color.secondary : Color.orange)
                        .frame(maxWidth: .infinity)
                } else {
                    HStack(alignment: .top, spacing: 4) {
                        ForEach(store.limits) { Ring(limit: $0, now: ctx.date) }
                    }
                }
                Spacer(minLength: 0)
                Text(footer(ctx.date)).font(.system(size: 9).monospacedDigit()).lineLimit(1)
                    .foregroundStyle(store.error != nil && !store.limits.isEmpty ? Color.orange : Color.secondary)
                    .frame(maxWidth: .infinity)
            }
            .padding(.horizontal, 14).padding(.top, 13).padding(.bottom, 10)
            .frame(width: 164, height: 164, alignment: .topLeading)
            .background(CardBackground())
            .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
            .onPreferenceChange(RowFramesKey.self) { frames in
                MainActor.assumeIsolated { store.frames = frames }
            }
            .contextMenu {
                Button("Refresh now") { store.refresh() }
                Divider()
                Button("Hide this widget") { WidgetManager.shared.setVisible(.codex, false) }
                Button("Quit MacBook Desktop Widget") { NSApp.terminate(nil) }
            }
            .padding(8)
        }
    }

    func footer(_ now: Date) -> String {
        guard let f = store.fetched, !store.limits.isEmpty else { return " " }
        if let e = store.error { return e }
        let m = Int(now.timeIntervalSince(f) / 60)
        return m < 1 ? "updated just now" : m < 60 ? "updated \(m) min ago" : "updated \(m / 60) h ago"
    }
}
