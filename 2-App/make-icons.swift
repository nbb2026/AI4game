// Draws the icons of both apps: swiftc -o /tmp/icons make-icons.swift && /tmp/icons
// Writes <app>/AppIcon.icns in the current folder; the results are committed, so this is only needed to change them.
import AppKit

func icon(_ out: String, _ top: NSColor, _ bottom: NSColor, _ draw: @escaping (CGContext) -> Void) {
    let set = NSTemporaryDirectory() + UUID().uuidString + ".iconset"
    try! FileManager.default.createDirectory(atPath: set, withIntermediateDirectories: true)
    for (name, px) in [("16x16", 16), ("16x16@2x", 32), ("32x32", 32), ("32x32@2x", 64), ("128x128", 128), ("128x128@2x", 256),
                       ("256x256", 256), ("256x256@2x", 512), ("512x512", 512), ("512x512@2x", 1024)] {
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                   isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        let g = NSGraphicsContext(bitmapImageRep: rep)!
        NSGraphicsContext.current = g
        g.cgContext.scaleBy(x: CGFloat(px) / 1024, y: CGFloat(px) / 1024)
        let shape = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
        NSGradient(starting: top, ending: bottom)!.draw(in: shape, angle: -90)
        draw(g.cgContext)
        g.flushGraphics()
        try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: set + "/icon_\(name).png"))
    }
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
    p.arguments = ["-c", "icns", set, "-o", out]
    try! p.run(); p.waitUntilExit()
    try? FileManager.default.removeItem(atPath: set)
}
func rgb(_ v: Int) -> NSColor { NSColor(srgbRed: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1) }
func card(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat = 52) {
    NSColor.white.withAlphaComponent(0.95).setFill()
    NSBezierPath(roundedRect: NSRect(x: x, y: y, width: w, height: h), xRadius: r, yRadius: r).fill()
}

// Cards: a quota ring, a price line and a list
icon("MacBook-Desktop-Widget/AppIcon.icns", rgb(0x5AB2F7), rgb(0x2A62D8)) { c in
    card(200, 530, 294, 294); card(530, 530, 294, 294); card(200, 200, 624, 294)
    c.setLineWidth(40); c.setLineCap(.round)
    c.setStrokeColor(rgb(0xDDE3EA).cgColor); c.strokeEllipse(in: CGRect(x: 262, y: 592, width: 170, height: 170))
    c.setStrokeColor(rgb(0x2FB457).cgColor)
    c.addArc(center: CGPoint(x: 347, y: 677), radius: 85, startAngle: .pi / 2, endAngle: -.pi * 0.8, clockwise: true); c.strokePath()
    c.setLineWidth(30); c.setLineJoin(.round); c.setStrokeColor(rgb(0xE8743B).cgColor)
    c.addLines(between: [CGPoint(x: 586, y: 620), CGPoint(x: 640, y: 690), CGPoint(x: 696, y: 655), CGPoint(x: 768, y: 745)]); c.strokePath()
    for (i, w) in [420.0, 320, 380].enumerated() {
        let y = 420.0 - Double(i) * 73
        c.setFillColor([rgb(0xE8743B), rgb(0x2A62D8), rgb(0xD93A3A)][i].cgColor); c.fill(CGRect(x: 256, y: y - 20, width: 40, height: 40))
        c.setFillColor(rgb(0xC9D1DB).cgColor); c.fill(CGRect(x: 326, y: y - 14, width: w, height: 28))
    }
}
// A page with a pen stroke
icon("Ink-Mirror/AppIcon.icns", rgb(0x6B5CE7), rgb(0x3A2A9E)) { c in
    card(190, 262, 644, 500, 48)
    c.setLineCap(.round); c.setStrokeColor(rgb(0xFFD84A).withAlphaComponent(0.6).cgColor); c.setLineWidth(74)
    c.move(to: CGPoint(x: 300, y: 420)); c.addLine(to: CGPoint(x: 640, y: 420)); c.strokePath()
    c.setStrokeColor(rgb(0x1F2A44).cgColor)
    var last: CGPoint?
    for i in 0...160 {
        let t = Double(i) / 160, p = CGPoint(x: 290 + t * 400 - 46 * sin(t * 22), y: 500 + 95 * cos(t * 22) - 20 * t)
        if let l = last { c.setLineWidth(16 + 20 * abs(sin(t * 11))); c.move(to: l); c.addLine(to: p); c.strokePath() }
        last = p
    }
    c.saveGState(); c.translateBy(x: last!.x, y: last!.y); c.rotate(by: -.pi / 4)      // the pen
    c.setFillColor(rgb(0xF6C9A0).cgColor); c.addLines(between: [CGPoint(x: 0, y: 0), CGPoint(x: -38, y: 84), CGPoint(x: 38, y: 84)]); c.fillPath()
    c.setFillColor(rgb(0xFF7A45).cgColor); c.fill(CGRect(x: -38, y: 84, width: 76, height: 190))
    c.setFillColor(rgb(0x1F2A44).cgColor); c.addLines(between: [CGPoint(x: 0, y: 0), CGPoint(x: -14, y: 31), CGPoint(x: 14, y: 31)]); c.fillPath()
    c.restoreGState()
}
