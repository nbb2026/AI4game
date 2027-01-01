// A small web server for the local network: sends the writing page to the tablet's browser and receives the strokes
// over a WebSocket. A client has to send the pairing key (the part after # in the address) before anything else.

import Foundation
import Network
import CryptoKit

@MainActor
final class Client {
    let conn: NWConnection
    var buffer = Data()
    var upgraded = false
    var paired = false
    var message = Data()        // parts of a split message
    var name = "Tablet"
    init(_ c: NWConnection) { conn = c }
}

@MainActor
final class Server {
    private(set) var port: UInt16
    let key: String
    private let html: Data
    private var listener: NWListener?
    private var clients: [ObjectIdentifier: Client] = [:]
    private var tries = 0
    var onMessage: ((Client, Data) -> Void)?
    var onPicture: ((Int, String, @escaping @Sendable (Data, String) -> Void) -> Void)?      // page, revision
    var onPaired: ((Client) -> Void)?
    var onChange: (() -> Void)?     // connections, port or error
    private(set) var error: String?
    var paired: [Client] { clients.values.filter(\.paired) }

    init(port: UInt16, key: String, html: Data) {
        self.port = port; self.key = key; self.html = html
    }

    func start() {
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true              // send each few points at once
        tcp.enableKeepalive = true
        tcp.keepaliveIdle = 5; tcp.keepaliveInterval = 3; tcp.keepaliveCount = 3
        let params = NWParameters(tls: nil, tcp: tcp)
        params.allowLocalEndpointReuse = true
        params.serviceClass = .interactiveVideo
        guard let l = try? NWListener(using: params, on: NWEndpoint.Port(rawValue: port)!) else { failed("port \(port)"); return }
        listener = l
        l.stateUpdateHandler = { [weak self] st in
            MainActor.assumeIsolated {
                guard let self else { return }
                switch st {
                case .ready: self.error = nil; self.onChange?()
                case .failed(let e): l.cancel(); self.failed(e.localizedDescription)
                default: break
                }
            }
        }
        l.newConnectionHandler = { [weak self] c in MainActor.assumeIsolated { self?.accept(c) } }
        l.start(queue: .main)
    }

    private func failed(_ why: String) {
        tries += 1
        if tries < 10 { port += 1; start() } else { error = "Could not start the server (\(why))"; onChange?() }
    }

    private func accept(_ c: NWConnection) {
        guard clients.count < 32 else { c.cancel(); return }
        let client = Client(c), id = ObjectIdentifier(client)
        clients[id] = client
        c.stateUpdateHandler = { [weak self] st in
            MainActor.assumeIsolated {
                switch st {
                case .failed, .cancelled: self?.drop(client)
                default: break
                }
            }
        }
        c.start(queue: .main)
        receive(client)
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self, weak client] in
            MainActor.assumeIsolated { if let client, !client.paired { self?.drop(client) } }
        }
    }

    private func drop(_ c: Client) {
        guard clients.removeValue(forKey: ObjectIdentifier(c)) != nil else { return }
        c.conn.cancel()
        if c.paired { c.paired = false; onChange?() }
    }

    private func receive(_ c: Client) {
        c.conn.receive(minimumIncompleteLength: 1, maximumLength: 1 << 18) { [weak self] data, _, done, err in
            MainActor.assumeIsolated {
                guard let self else { return }
                if let data, !data.isEmpty {
                    c.buffer.append(data)
                    if c.upgraded { self.frames(c) } else { self.http(c) }
                }
                if done || err != nil { self.drop(c) } else if self.clients[ObjectIdentifier(c)] != nil { self.receive(c) }
            }
        }
    }

    // MARK: HTTP

    private func http(_ c: Client) {
        guard let end = c.buffer.range(of: Data("\r\n\r\n".utf8)) else {
            if c.buffer.count > 16384 { drop(c) }
            return
        }
        let head = String(decoding: c.buffer[..<end.lowerBound], as: UTF8.self).components(separatedBy: "\r\n")
        c.buffer = Data(c.buffer[end.upperBound...])
        var h: [String: String] = [:]
        for l in head.dropFirst() {
            if let k = l.firstIndex(of: ":") { h[l[..<k].lowercased()] = l[l.index(after: k)...].trimmingCharacters(in: .whitespaces) }
        }
        let parts = head[0].split(separator: " ")
        guard parts.count >= 2, parts[0] == "GET" else { reply(c, "405 Method Not Allowed", "text/plain", Data()); return }
        let path = parts[1].split(separator: "?").first.map(String.init) ?? "/"
        if path == "/ws", h["upgrade"]?.lowercased() == "websocket", let k = h["sec-websocket-key"] {
            let accept = Data(Insecure.SHA1.hash(data: Data((k + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").utf8))).base64EncodedString()
            c.upgraded = true
            send(c, raw: Data("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: \(accept)\r\n\r\n".utf8))
            frames(c)
        } else if path == "/bg" {
            let q = URLComponents(string: String(parts[1]))?.queryItems ?? []
            func v(_ n: String) -> String? { q.first { $0.name == n }?.value }
            guard v("k") == key, let i = v("i").flatMap(Int.init), let r = v("r"), let get = onPicture else { reply(c, "403 Forbidden", "text/plain", Data()); return }
            get(i, r) { [weak self] data, type in
                DispatchQueue.main.async {
                    MainActor.assumeIsolated { data.isEmpty ? self?.reply(c, "404 Not Found", "text/plain", Data()) : self?.reply(c, "200 OK", type, data) }
                }
            }
        } else if path == "/" {
            reply(c, "200 OK", "text/html; charset=utf-8", html)
        } else {
            reply(c, "404 Not Found", "text/plain", Data("Not found".utf8))
        }
    }

    private func reply(_ c: Client, _ status: String, _ type: String, _ body: Data) {
        let head = "HTTP/1.1 \(status)\r\nContent-Type: \(type)\r\nContent-Length: \(body.count)\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\nConnection: close\r\n\r\n"
        c.conn.send(content: Data(head.utf8) + body, completion: .contentProcessed { [weak self] _ in
            MainActor.assumeIsolated { self?.drop(c) }
        })
    }

    // MARK: WebSocket

    private func frames(_ c: Client) {
        let limit = c.paired ? 64 << 20 : 4096
        while true {
            let b = [UInt8](c.buffer.prefix(14))
            guard b.count >= 2 else { return }
            let fin = b[0] & 0x80 != 0, op = b[0] & 0x0f
            guard b[1] & 0x80 != 0 else { drop(c); return }      // browsers always mask
            var len = Int(b[1] & 0x7f), at = 2
            if len == 126 { guard b.count >= 4 else { return }; len = Int(b[2]) << 8 | Int(b[3]); at = 4 }
            else if len == 127 {
                guard b.count >= 10 else { return }
                guard b[2] == 0, b[3] == 0, b[4] == 0, b[5] == 0 else { drop(c); return }
                len = b[6...9].reduce(0) { $0 << 8 | Int($1) }; at = 10
            }
            guard len + c.message.count <= limit else { drop(c); return }
            guard c.buffer.count >= at + 4 + len else { return }
            let mask = Array(b[at..<at + 4])
            var body = [UInt8](c.buffer.dropFirst(at + 4).prefix(len))
            for i in body.indices { body[i] ^= mask[i & 3] }
            c.buffer = Data(c.buffer.dropFirst(at + 4 + len))
            switch op {
            case 0, 1, 2:
                c.message.append(contentsOf: body)
                if fin { let m = c.message; c.message = Data(); got(c, m) }
            case 8: drop(c); return
            case 9: send(c, raw: Self.frame(Data(body), op: 10))
            default: break
            }
            if clients[ObjectIdentifier(c)] == nil { return }
        }
    }

    private func got(_ c: Client, _ m: Data) {
        if c.paired { onMessage?(c, m); return }
        let hello = (try? JSONSerialization.jsonObject(with: m)) as? [String: Any]
        guard hello?["t"] as? String == "hello", hello?["key"] as? String == key else {
            send(c, Data(#"{"t":"refused"}"#.utf8))
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { MainActor.assumeIsolated { self.drop(c) } }
            return
        }
        if let n = hello?["name"] as? String { c.name = String(n.prefix(40)) }
        c.paired = true
        onPaired?(c)
        onChange?()
    }

    func send(_ c: Client, _ text: Data) { send(c, raw: Self.frame(text, op: 1)) }
    func broadcast(_ text: Data, except: Client? = nil) { for c in paired where c !== except { send(c, text) } }
    private func send(_ c: Client, raw: Data) { c.conn.send(content: raw, completion: .contentProcessed { _ in }) }

    nonisolated private static func frame(_ d: Data, op: UInt8) -> Data {
        var f = Data([0x80 | op])
        if d.count < 126 { f.append(UInt8(d.count)) }
        else if d.count < 65536 { f.append(contentsOf: [126, UInt8(d.count >> 8), UInt8(d.count & 255)]) }
        else { f.append(127); for s in stride(from: 56, through: 0, by: -8) { f.append(UInt8(d.count >> s & 255)) } }
        return f + d
    }

    /// This Mac's addresses on Wi-Fi and Ethernet.
    nonisolated static func addresses() -> [String] {
        var out: [(String, String)] = [], list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return [] }
        defer { freeifaddrs(list) }
        var p = list
        while let i = p {
            defer { p = i.pointee.ifa_next }
            let name = String(cString: i.pointee.ifa_name)
            guard let a = i.pointee.ifa_addr, a.pointee.sa_family == UInt8(AF_INET), name.hasPrefix("en") || name.hasPrefix("bridge") else { continue }
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            getnameinfo(a, socklen_t(a.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST)
            let s = String(cString: host)
            if !s.hasPrefix("169.254.") { out.append((name, s)) }
        }
        return out.sorted { $0.0 < $1.0 }.map(\.1)
    }
}
