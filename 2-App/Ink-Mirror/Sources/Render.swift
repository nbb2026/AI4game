// Draws strokes with Core Graphics. web/index.html has the same method in JavaScript: keep the two alike.
// A pen stroke is a chain of curves through the middles between its points, each as wide as the pen pressure made it.

import AppKit

enum Render {
    static func color(_ hex: String) -> CGColor {
        let v = UInt32(hex.dropFirst(), radix: 16) ?? 0
        return CGColor(srgbRed: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1)
    }

    /// `ctx` must be in page units with y pointing down. On slides the highlighter lies over the picture instead of
    /// mixing with it: that also shows on dark slides, and looks the same over a running slide show.
    static func stroke(_ s: Stroke, in ctx: CGContext, slide: Bool) {
        let n = s.count
        guard n > 0 else { return }
        func p(_ i: Int) -> CGPoint { CGPoint(x: s.pts[i * 3], y: s.pts[i * 3 + 1]) }
        func mid(_ a: CGPoint, _ b: CGPoint) -> CGPoint { CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2) }
        ctx.saveGState()
        defer { ctx.restoreGState() }
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)
        let c = color(s.color)
        if s.tool == "marker" {
            if !slide { ctx.setBlendMode(.multiply) }
            ctx.setStrokeColor(c.copy(alpha: 0.4)!)
            ctx.setLineWidth(s.pts[2])
            ctx.move(to: p(0))
            if n == 1 { ctx.addLine(to: CGPoint(x: p(0).x + 0.01, y: p(0).y)) }
            for i in stride(from: 1, to: n - 1, by: 1) { ctx.addQuadCurve(to: mid(p(i), p(i + 1)), control: p(i)) }
            if n > 1 { ctx.addLine(to: p(n - 1)) }
            ctx.strokePath()
            return
        }
        ctx.setStrokeColor(c)
        if n == 1 {
            ctx.setFillColor(c)
            let r = s.pts[2] / 2
            ctx.fillEllipse(in: CGRect(x: p(0).x - r, y: p(0).y - r, width: 2 * r, height: 2 * r))
            return
        }
        for i in 0..<n {
            ctx.setLineWidth(s.pts[i * 3 + 2])
            if i == 0 { ctx.move(to: p(0)); ctx.addLine(to: mid(p(0), p(1))) }
            else if i == n - 1 { ctx.move(to: mid(p(i - 1), p(i))); ctx.addLine(to: p(i)) }
            else { ctx.move(to: mid(p(i - 1), p(i))); ctx.addQuadCurve(to: mid(p(i), p(i + 1)), control: p(i)) }
            ctx.strokePath()
        }
    }

    static func page(_ p: Page, in ctx: CGContext, _ slides: SlideImages?) {
        paper(p, in: ctx, slides)
        for s in p.strokes { stroke(s, in: ctx, slide: p.bg != nil) }
    }

    /// White, or the slide.
    static func paper(_ p: Page, in ctx: CGContext, _ slides: SlideImages?) {
        ctx.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: p.w, height: p.h))
        guard let g = p.bg.flatMap({ slides?.page($0) }) else { return }
        let box = g.getBoxRect(.cropBox)
        ctx.saveGState()
        ctx.translateBy(x: 0, y: p.h)
        ctx.scaleBy(x: p.w / box.width, y: -p.h / box.height)
        ctx.translateBy(x: -box.minX, y: -box.minY)
        ctx.interpolationQuality = .high
        ctx.drawPDFPage(g)
        ctx.restoreGState()
    }

    /// Vector PDF of the pages that have something on them; of slides, all.
    static func pdf(_ book: Book, _ slides: SlideImages?) -> Data? {
        let pages = book.pages.filter { !$0.strokes.isEmpty || $0.bg != nil }
        let data = NSMutableData()
        guard !pages.isEmpty, let consumer = CGDataConsumer(data: data), let ctx = CGContext(consumer: consumer, mediaBox: nil, nil) else { return nil }
        let k = 0.8     // 1000 units = 800 pt, about the width of a landscape sheet
        for p in pages {
            var box = CGRect(x: 0, y: 0, width: p.w * k, height: p.h * k)
            ctx.beginPage(mediaBox: &box)
            ctx.translateBy(x: 0, y: box.height)
            ctx.scaleBy(x: k, y: -k)
            ctx.clip(to: CGRect(x: 0, y: 0, width: p.w, height: p.h))
            page(p, in: ctx, slides)
            ctx.endPage()
        }
        ctx.closePDF()
        return data as Data
    }

    static func image(_ p: Page, width: Int, _ slides: SlideImages?) -> CGImage? {
        let k = Double(width) / p.w
        guard let ctx = bitmap(width, max(1, Int((p.h * k).rounded()))) else { return nil }
        ctx.translateBy(x: 0, y: CGFloat(ctx.height))
        ctx.scaleBy(x: k, y: -k)
        page(p, in: ctx, slides)
        return ctx.makeImage()
    }

    static func bitmap(_ w: Int, _ h: Int) -> CGContext? {
        CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                  bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    }
}
