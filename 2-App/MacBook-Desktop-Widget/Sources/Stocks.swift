// Stocks widget: price lines of a few U.S. stocks over a chosen period (1 day to 5 years, picked from the menu in
// the card's top-right corner; 12 months at first), with the latest price and the change over the period. Data: Yahoo Finance's public chart feed (no key), every 15
// minutes; only the ticker symbols are sent. A stock listed during the period is drawn from its first day.
// Settings (UserDefaults): `stocks.symbols` = the tickers, e.g.
//   defaults write io.github.nbb2026.macbookdesktopwidget stocks.symbols -array AAPL MSFT
// Prices can be delayed and are for information only.

import SwiftUI
import AppKit

enum StockPeriod: String, CaseIterable {
    case day = "1d", week = "5d", month = "1mo", months3 = "3mo", months6 = "6mo", year = "1y", years5 = "5y"   // Yahoo's `range`
    var title: String {
        switch self {
        case .day: return "1 day"
        case .week: return "1 week"
        case .month: return "1 month"
        case .months3: return "3 months"
        case .months6: return "6 months"
        case .year: return "12 months"
        case .years5: return "5 years"
        }
    }
    var interval: String {
        switch self {
        case .day: return "5m"
        case .week: return "30m"
        default: return "1d"     // daily for 5 years too, so "since IPO" is the same in every period
        }
    }
}

struct StockSeries: Codable, Identifiable {
    var symbol: String
    var name: String
    var closes: [Double]        // closes, oldest first; the last one is the latest price
    var firstDay: Date          // date of the first close
    var listed: Date?           // first trading day ever
    var id: String { symbol }

    var last: Double? { closes.last }
    var change: Double? {
        guard let a = closes.first, let b = closes.last, a > 0 else { return nil }
        return b / a - 1
    }
    /// Listed after the start of the period, so the line starts at its first trading day.
    var partial: Bool { listed.map { $0 > firstDay.addingTimeInterval(-86400) } ?? false }
}

@MainActor
final class StockStore: ObservableObject {
    static let shared = StockStore()
    static let defaultSymbols = ["ANT", "NVDA", "WDC", "MU", "STX", "AAPL"]
    @Published var series: [StockSeries] = []
    @Published private(set) var period = StockPeriod.year
    private var loaded: [StockPeriod: (series: [StockSeries], at: Date)] = [:]   // so switching back is instant
    @Published var fetched: Date?
    @Published var busy = false
    @Published var error: String?
    var frames: [String: CGRect] = [:]    // the refresh button and the rows, for click hit-testing
    private var timer: Timer?
    private var lastTry = Date.distantPast
    private var generation = 0
    private let d = UserDefaults.standard

    var symbols: [String] {
        let s = (d.stringArray(forKey: "stocks.symbols") ?? Self.defaultSymbols)
            .map { $0.trimmingCharacters(in: .whitespaces).uppercased() }.filter { !$0.isEmpty }
        return Array((s.isEmpty ? Self.defaultSymbols : s).prefix(6))
    }

    init() {
        if let p = d.string(forKey: "stocks.period").flatMap(StockPeriod.init(rawValue:)) { period = p }
        if (d.string(forKey: "stocks.lastPeriod") ?? StockPeriod.year.rawValue) == period.rawValue,
           let data = d.data(forKey: "stocks.last"), let s = try? JSONDecoder().decode([StockSeries].self, from: data) {
            series = s
            fetched = d.object(forKey: "stocks.lastAt") as? Date
        }
        if let fetched { loaded[period] = (series, fetched) }
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
        refresh()
    }

    private func tick() {
        if Date().timeIntervalSince(lastTry) >= 15 * 60 { refresh() }
    }

    func setPeriod(_ p: StockPeriod) {
        guard p != period else { return }
        period = p
        d.set(p.rawValue, forKey: "stocks.period")
        series = loaded[p]?.series ?? []
        fetched = loaded[p]?.at
        error = nil
        busy = false      // a fetch still running for the old period is dropped when it returns
        refresh()
    }

    /// The period menu, opened at the mouse. Cards handle clicks themselves, so a SwiftUI Menu would not open.
    func showPeriodMenu() {
        let menu = NSMenu()
        for p in StockPeriod.allCases {
            let item = NSMenuItem(title: p.title, action: #selector(StockMenuTarget.pick(_:)), keyEquivalent: "")
            item.target = StockMenuTarget.shared
            item.representedObject = p.rawValue
            item.state = p == period ? .on : .off
            menu.addItem(item)
        }
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    func refresh() {
        guard !busy else { return }
        busy = true
        lastTry = Date()
        let syms = symbols, period = period
        generation += 1
        let mine = generation
        Task {
            var got: [String: StockSeries] = [:]
            var failed = 0
            await withTaskGroup(of: (String, StockSeries?).self) { group in
                for s in syms { group.addTask { (s, await Self.fetch(s, period)) } }
                for await (s, r) in group { if let r { got[s] = r } else { failed += 1 } }
            }
            guard mine == generation else { return }     // the period changed meanwhile
            let old = Dictionary(series.map { ($0.symbol, $0) }, uniquingKeysWith: { a, _ in a })
            // Keep the last good line for a stock whose fetch failed this time.
            series = syms.compactMap { got[$0] ?? old[$0] }
            if !got.isEmpty {
                let now = Date()
                fetched = now
                loaded[period] = (series, now)
                if let data = try? JSONEncoder().encode(series) {
                    d.set(data, forKey: "stocks.last")
                    d.set(now, forKey: "stocks.lastAt")
                    d.set(period.rawValue, forKey: "stocks.lastPeriod")
                }
            }
            let msg: String? = failed == 0 ? nil : (got.isEmpty ? "Offline" : "\(failed) not loaded")
            if let msg, msg != error { Store.log("stocks: \(msg)") }
            error = msg
            busy = false
        }
    }

    nonisolated static func fetch(_ symbol: String, _ period: StockPeriod) async -> StockSeries? {
        guard let enc = symbol.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: ".-^"))),
              let url = URL(string: "https://query1.finance.yahoo.com/v8/finance/chart/\(enc)?range=\(period.rawValue)&interval=\(period.interval)") else { return nil }
        var req = URLRequest(url: url, timeoutInterval: 20)
        req.setValue("Mozilla/5.0", forHTTPHeaderField: "User-Agent")
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let r = ((j["chart"] as? [String: Any])?["result"] as? [[String: Any]])?.first,
              let meta = r["meta"] as? [String: Any],
              let ts = r["timestamp"] as? [Double],
              let q = ((r["indicators"] as? [String: Any])?["quote"] as? [[String: Any]])?.first,
              let raw = q["close"] as? [Any] else { return nil }
        var closes: [Double] = [], first: Date?
        for (i, v) in raw.enumerated() {
            guard let c = v as? Double, c > 0 else { continue }
            if first == nil, i < ts.count { first = Date(timeIntervalSince1970: ts[i]) }
            closes.append(c)
        }
        // The latest price during the trading day; the feed's last close can lag behind it.
        if let p = meta["regularMarketPrice"] as? Double, p > 0, !closes.isEmpty { closes[closes.count - 1] = p }
        // One day is measured from the close of the trading day before, as stock sites do.
        if period == .day, let p = meta["chartPreviousClose"] as? Double, p > 0, !closes.isEmpty { closes.insert(p, at: 0) }
        guard closes.count >= 2, let first else { return nil }
        let name = shortName((meta["longName"] as? String) ?? (meta["shortName"] as? String) ?? symbol)
        return StockSeries(symbol: symbol, name: name, closes: closes, firstDay: first,
                           listed: (meta["firstTradeDate"] as? Double).map { Date(timeIntervalSince1970: $0) })
    }

    /// "Micron Technology, Inc." → "Micron", "Western Digital Corporation" → "Western Digital".
    nonisolated static func shortName(_ s: String) -> String {
        var words = (s.split(separator: ",").first.map(String.init) ?? s).split(separator: " ").map(String.init)
        let drop: Set<String> = ["inc", "inc.", "corp", "corp.", "corporation", "co", "co.", "plc", "ltd", "ltd.",
                                 "holdings", "technology", "technologies", "group", "company", "pbc", "n.v.", "s.a."]
        while words.count > 1, let w = words.last, drop.contains(w.lowercased()) { words.removeLast() }
        return words.joined(separator: " ")
    }

    func open(_ symbol: String) {
        if let url = URL(string: "https://finance.yahoo.com/quote/\(symbol)") { NSWorkspace.shared.open(url) }
    }

    /// A click at `p` (window coordinates, as the frames): the refresh button, the period or a row.
    func click(at p: CGPoint) {
        if frames["refresh"]?.insetBy(dx: -5, dy: -5).contains(p) == true { refresh(); return }
        if frames["period"]?.insetBy(dx: -5, dy: -5).contains(p) == true {
            // after the hosting view's mouse-tracking loop ends, so the menu gets the next clicks
            DispatchQueue.main.async { MainActor.assumeIsolated { self.showPeriodMenu() } }
            return
        }
        if let hit = frames.first(where: { $0.key.hasPrefix("stock.") && $0.value.contains(p) }) {
            open(String(hit.key.dropFirst("stock.".count)))
        }
    }
}

@MainActor
final class StockMenuTarget: NSObject {
    static let shared = StockMenuTarget()
    @objc func pick(_ item: NSMenuItem) {
        if let p = (item.representedObject as? String).flatMap(StockPeriod.init(rawValue:)) { StockStore.shared.setPeriod(p) }
    }
}

// MARK: - View

/// The price line, scaled to its own low and high, with a soft fill under it.
struct Sparkline: View {
    let values: [Double]
    let color: Color

    var body: some View {
        GeometryReader { g in
            let lo = values.min() ?? 0, hi = values.max() ?? 1, span = max(hi - lo, hi * 0.0001)
            let n = max(values.count - 1, 1)
            let pts = values.enumerated().map { i, v in
                CGPoint(x: g.size.width * CGFloat(i) / CGFloat(n),
                        y: 2 + (g.size.height - 4) * CGFloat(1 - (v - lo) / span))
            }
            let line = Path { p in p.addLines(pts) }
            ZStack {
                Path { p in
                    p.addLines(pts)
                    p.addLine(to: CGPoint(x: pts.last?.x ?? 0, y: g.size.height))
                    p.addLine(to: CGPoint(x: pts.first?.x ?? 0, y: g.size.height))
                    p.closeSubpath()
                }
                .fill(LinearGradient(colors: [color.opacity(0.22), color.opacity(0.02)], startPoint: .top, endPoint: .bottom))
                line.stroke(color, style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
                if let e = pts.last {
                    Circle().fill(color).frame(width: 5, height: 5).position(e)
                }
            }
        }
    }
}

// Two grid cells each way: 344×344 card, inset 8pt in a 360×360 window.
struct StocksWidgetView: View {
    @ObservedObject var store: StockStore
    @Environment(\.cardDimmed) var dimmed      // see-through glass: grey would hide red, so use plain text there
    static let up = Color(red: 0.13, green: 0.66, blue: 0.33)
    static let down = Color(red: 0.90, green: 0.25, blue: 0.22)

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 5) {
                Image(systemName: "chart.line.uptrend.xyaxis").foregroundStyle(Self.up)
                Text("Stocks").font(.system(size: 14, weight: .bold))
                RefreshChip(busy: store.busy).padding(.leading, 3)
                Spacer()
                if !store.busy, let err = store.error {
                    Text(err).font(.system(size: 9, weight: .semibold)).foregroundStyle(.orange).lineLimit(1)
                }
                HStack(spacing: 3) {
                    Text(store.period.title).font(.system(size: 10, weight: .semibold))
                    Image(systemName: "chevron.down").font(.system(size: 7, weight: .bold))
                }
                .foregroundStyle(Color.primary.opacity(0.75))
                .padding(.horizontal, 8).frame(height: 20)
                .background(Capsule().fill(Color.primary.opacity(0.08)))
                .fixedSize()
                .background(GeometryReader { g in
                    Color.clear.preference(key: RowFramesKey.self, value: ["period": g.frame(in: .global)])
                })
            }
            .padding(.bottom, 6)
            if store.series.isEmpty {
                Spacer()
                Text(store.busy ? "Loading prices…" : "No prices yet").font(.system(size: 11)).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity)
                Spacer()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(store.series.enumerated()), id: \.element.id) { i, s in
                        if i > 0 { Divider().opacity(0.5) }
                        row(s).frame(maxHeight: .infinity)
                    }
                }
            }
            Text(footer).font(.system(size: 9).monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
                .padding(.top, 4)
        }
        .padding(.horizontal, 16).padding(.top, 13).padding(.bottom, 10)
        .frame(width: 344, height: 344, alignment: .topLeading)
        .background(CardBackground())
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .onPreferenceChange(RowFramesKey.self) { frames in
            MainActor.assumeIsolated { store.frames = frames }
        }
        .contextMenu {
            Button("Refresh now") { store.refresh() }
            Picker("Period", selection: Binding(get: { store.period }, set: { store.setPeriod($0) })) {
                ForEach(StockPeriod.allCases, id: \.self) { Text($0.title).tag($0) }
            }
            Divider()
            Button("Hide this widget") { WidgetManager.shared.setVisible(.stock, false) }
            Button("Quit MacBook Desktop Widget") { NSApp.terminate(nil) }
        }
        .padding(8)
    }

    func row(_ s: StockSeries) -> some View {
        let ch = s.change ?? 0, color = dimmed ? Color.primary : (ch >= 0 ? Self.up : Self.down)
        return HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 1) {
                Text(s.symbol).font(.system(size: 13, weight: .bold))
                Text(s.name).font(.system(size: 9)).foregroundStyle(.secondary).lineLimit(1)
            }
            .frame(width: 76, alignment: .leading)
            Sparkline(values: s.closes, color: color).frame(height: 30)
            VStack(alignment: .trailing, spacing: 1) {
                Text(price(s.last)).font(.system(size: 12, weight: .semibold).monospacedDigit())
                Text(percent(s.change) + (s.partial ? " since IPO" : ""))
                    .font(.system(size: 9, weight: .semibold).monospacedDigit()).foregroundStyle(color).lineLimit(1)
            }
            .frame(width: 94, alignment: .trailing)
        }
        .contentShape(Rectangle())
        .background(GeometryReader { g in
            Color.clear.preference(key: RowFramesKey.self, value: ["stock." + s.symbol: g.frame(in: .global)])
        })
    }

    func price(_ v: Double?) -> String {
        guard let v else { return "–" }
        return "$" + v.formatted(.number.precision(.fractionLength(2)))
    }

    func percent(_ v: Double?) -> String {
        guard let v else { return "–" }
        return (v >= 0 ? "+" : "−") + abs(v * 100).formatted(.number.precision(.fractionLength(store.period == .day ? 2 : 1))) + "%"
    }

    var footer: String {
        guard let f = store.fetched else { return "Yahoo Finance" }
        let t = f.formatted(date: Calendar.current.isDateInToday(f) ? .omitted : .abbreviated, time: .shortened)
        return "Yahoo Finance · updated \(t) · click a stock for more"
    }
}
