// The notebook: pages of strokes, and the operations the tablet sends to change it.
// A page is 1000 units wide; its height keeps the shape of the tablet's writing area when the page was made,
// so the layout is the same on both screens whatever their size.

import Foundation

struct Stroke: Codable {
    var id: String
    var tool: String            // "pen" or "marker" (see-through highlighter)
    var color: String           // #rrggbb
    var pts: [Double]           // x, y, width, x, y, width, ...
    var count: Int { pts.count / 3 }
}

struct Page: Codable {
    var id: String
    var w: Double
    var h: Double
    var strokes: [Stroke] = []
    var bg: Int?                // slide: its page in the notebook's PDF
}

struct Book: Codable {
    var id: String
    var created: Date
    var pages: [Page] = []
    var cur: String?            // page shown on the tablet
    var rev: String?            // slides: changes when the PDF does
    var removed: [Page]?        // slides with ink that were deleted or hidden, in case they come back

    static func new() -> Book {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH.mm.ss"
        return Book(id: f.string(from: Date()), created: Date())
    }
    var isEmpty: Bool { pages.allSatisfy { $0.strokes.isEmpty } }
}

/// One change. Applying the same one twice gives the same result, so the tablet can send again what it is unsure of.
struct Op: Codable {
    var t: String               // begin, pts, end, del, add, page, show
    var b: String?              // the notebook it belongs to
    var n: Int?                 // the tablet's sequence number, sent back as an acknowledgement
    var page: String?
    var id: String?
    var tool: String?
    var color: String?
    var i: Int?                 // pts: index of the first point sent
    var pts: [Double]?
    var ids: [String]?
    var strokes: [Stroke]?
    var ats: [Int]?             // add: where each stroke goes (drawing order)
    var w: Double?
    var h: Double?
    var after: String?          // page: the page it follows
}

enum Change { case none, live(String, Int), ended(String), all }   // what has to be drawn again

extension Book {
    mutating func apply(_ op: Op) -> Change {
        guard let pid = op.page else { return .none }
        if op.t == "page" {
            guard !pages.contains(where: { $0.id == pid }) else { cur = pid; return .all }
            let w = op.w ?? 1000, h = op.h ?? 625
            guard w.isFinite, h.isFinite, w > 0, h > 0, h / w < 20, w / h < 20 else { return .none }
            let at = op.after.flatMap { a in pages.firstIndex { $0.id == a } }.map { $0 + 1 } ?? pages.count
            pages.insert(Page(id: pid, w: w, h: h), at: at)
            cur = pid
            return .all
        }
        guard let p = pages.firstIndex(where: { $0.id == pid }) else { return .none }
        func find(_ id: String?) -> Int? { pages[p].strokes.lastIndex { $0.id == id } }
        switch op.t {
        case "show":
            cur = pid
            return .all
        case "begin":
            guard let id = op.id, let pts = op.pts, pts.count >= 3, pts.count % 3 == 0 else { return .none }
            let s = Stroke(id: id, tool: op.tool ?? "pen", color: op.color ?? "#000000", pts: pts)
            cur = pid
            if let k = find(id) { pages[p].strokes[k] = s; return .all }
            pages[p].strokes.append(s)
            return .live(id, 0)
        case "pts":
            guard let k = find(op.id), let i = op.i, let pts = op.pts, pts.count % 3 == 0,
                  i >= 0, i <= pages[p].strokes[k].count else { return .none }
            let have = pages[p].strokes[k].pts.count
            if i * 3 < have { pages[p].strokes[k].pts.removeSubrange(i * 3 ..< have) }
            pages[p].strokes[k].pts.append(contentsOf: pts)
            return .live(op.id!, i)
        case "end":
            return find(op.id) == nil ? .none : .ended(op.id!)
        case "del":
            let ids = Set(op.ids ?? [])
            pages[p].strokes.removeAll { ids.contains($0.id) }
            return .all
        case "add":
            for (k, s) in (op.strokes ?? []).enumerated() where find(s.id) == nil && s.pts.count >= 3 && s.pts.count % 3 == 0 {
                let at = (op.ats.flatMap { k < $0.count ? $0[k] : nil }) ?? pages[p].strokes.count
                pages[p].strokes.insert(s, at: min(max(0, at), pages[p].strokes.count))
            }
            return .all
        default:
            return .none
        }
    }
}

extension Book {
    /// Makes the pages follow the slides; each keeps its ink wherever it moved.
    mutating func setSlides(_ ids: [Int], w: Double, h: Double, rev: String) {
        var old = Dictionary((pages + (removed ?? [])).map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        pages = ids.enumerated().map { i, id in
            var p = old.removeValue(forKey: "s\(id)") ?? Page(id: "s\(id)", w: 1000, h: 0)
            p.h = (100_000 * h / w).rounded() / 100
            p.bg = i + 1
            return p
        }
        removed = old.values.filter { !$0.strokes.isEmpty }
        self.rev = rev
        if !pages.contains(where: { $0.id == cur }) { cur = pages.first?.id }
    }
}

/// Notebooks on disk, one JSON file each.
enum Library {
    static let folder: URL = {
        let env = ProcessInfo.processInfo.environment["INKMIRROR_DATA"]
        let u = env.map { URL(fileURLWithPath: $0) } ??
            FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Ink Mirror")
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }()
    private static let queue = DispatchQueue(label: "save")
    static func slides(_ id: String) -> URL {
        let d = folder.appendingPathComponent("Slides")
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d.appendingPathComponent(id + ".pdf")
    }
    static func exists(_ id: String) -> Bool { FileManager.default.fileExists(atPath: url(id).path) }
    private static func url(_ id: String) -> URL { folder.appendingPathComponent(id + ".json") }

    static func save(_ b: Book, wait: Bool = false) {
        guard !b.isEmpty || FileManager.default.fileExists(atPath: url(b.id).path) else { return }
        let work = {
            do { try JSONEncoder().encode(b).write(to: url(b.id), options: .atomic) }
            catch { NSLog("Ink Mirror: could not save: \(error.localizedDescription)") }
        }
        if wait { queue.sync(execute: work) } else { queue.async(execute: work) }
    }
    static func load(_ id: String) -> Book? {
        (try? Data(contentsOf: url(id))).flatMap { try? JSONDecoder().decode(Book.self, from: $0) }
    }
    /// Last used first.
    static func list() -> [String] {
        ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [])
            .filter { $0.pathExtension == "json" }
            .map { ($0.deletingPathExtension().lastPathComponent, (try? $0.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast) }
            .sorted { $0.1 > $1.1 }.map(\.0)
    }
}
