// The Pipeline logo (ADR-016, option 3), drawn in code from the same numbers
// as the SVG masters in assets/ - no image files at runtime, no SF Symbol.
//
//   assets/logo-template.svg -> Logo.template  (one colour, menu bar, template image)
//   assets/logo.svg          -> Logo.colour    (app icon, built by menubar/Tools/make_icon/main.swift)
//
// Both masters use a 64 x 64 viewBox with y pointing down. The numbers below
// are copied from the SVG files (menubar/Tests checks they still match).

import AppKit

enum Logo {
    struct Dot {
        let x: CGFloat
        let y: CGFloat
        let r: CGFloat
        let rgb: UInt32      // fill colour (colour master); the template is all black
    }

    /// A dotted handover line: "M x1 y H x2", stroke-dasharray "1 3", round caps.
    struct Line {
        let x1: CGFloat
        let x2: CGFloat
        let y: CGFloat
    }

    struct Mark {
        let dots: [Dot]
        let lines: [Line]
        let lineWidth: CGFloat
        let lineRGB: UInt32
        let lineOpacity: CGFloat
        let dash: [CGFloat]
    }

    static let viewBox: CGFloat = 64

    /// assets/logo-template.svg: four solid dots reading as an arrow.
    static let template = Mark(dots: [
        Dot(x: 12, y: 16, r: 7, rgb: 0x000000),
        Dot(x: 12, y: 48, r: 7, rgb: 0x000000),
        Dot(x: 32, y: 32, r: 7, rgb: 0x000000),
        Dot(x: 53, y: 32, r: 9, rgb: 0x000000),
    ], lines: [], lineWidth: 0, lineRGB: 0, lineOpacity: 0, dash: [])

    /// assets/logo.svg: four teal/lime dots, two violet, one white; dotted handover lines.
    static let colour = Mark(dots: [
        Dot(x: 12, y: 14, r: 4, rgb: 0x2DD4BF),
        Dot(x: 12, y: 26, r: 4, rgb: 0x2DD4BF),
        Dot(x: 12, y: 38, r: 4, rgb: 0xA3E635),
        Dot(x: 12, y: 50, r: 4, rgb: 0x2DD4BF),
        Dot(x: 32, y: 22, r: 4.5, rgb: 0xA78BFA),
        Dot(x: 32, y: 42, r: 4.5, rgb: 0xA78BFA),
        Dot(x: 52, y: 32, r: 6.5, rgb: 0xFFFFFF),
    ], lines: [
        Line(x1: 17, x2: 29, y: 32),
        Line(x1: 35, x2: 47, y: 32),
    ], lineWidth: 1.4, lineRGB: 0x94A3B8, lineOpacity: 0.8, dash: [1, 3])

    static let ground = color(0x070B16)

    static func color(_ rgb: UInt32, alpha: CGFloat = 1) -> CGColor {
        return CGColor(red: CGFloat((rgb >> 16) & 0xFF) / 255, green: CGFloat((rgb >> 8) & 0xFF) / 255,
                       blue: CGFloat(rgb & 0xFF) / 255, alpha: alpha)
    }

    /// Bounding box of the drawn mark in viewBox units (dots plus line caps).
    static func bounds(_ mark: Mark) -> CGRect {
        var box = CGRect.null
        for d in mark.dots {
            box = box.union(CGRect(x: d.x - d.r, y: d.y - d.r, width: d.r * 2, height: d.r * 2))
        }
        let h = mark.lineWidth / 2
        for l in mark.lines {
            box = box.union(CGRect(x: l.x1 - h, y: l.y - h, width: l.x2 - l.x1 + mark.lineWidth, height: mark.lineWidth))
        }
        return box
    }

    /// Draws a mark into `ctx`, whose current space must be the 64 x 64 viewBox
    /// with y pointing down. `monochrome` paints everything in black (template).
    static func draw(_ mark: Mark, in ctx: CGContext, monochrome: Bool) {
        ctx.saveGState()
        if !mark.lines.isEmpty {
            // The SVG group opacity applies to lines that never overlap, so a
            // per-stroke alpha gives the same pixels.
            ctx.setStrokeColor(monochrome ? CGColor(gray: 0, alpha: 1) : color(mark.lineRGB, alpha: mark.lineOpacity))
            ctx.setLineWidth(mark.lineWidth)
            ctx.setLineCap(.round)
            ctx.setLineDash(phase: 0, lengths: mark.dash)
            for l in mark.lines {
                ctx.move(to: CGPoint(x: l.x1, y: l.y))
                ctx.addLine(to: CGPoint(x: l.x2, y: l.y))
                ctx.strokePath()
            }
        }
        for d in mark.dots {
            ctx.setFillColor(monochrome ? CGColor(gray: 0, alpha: 1) : color(d.rgb))
            ctx.fillEllipse(in: CGRect(x: d.x - d.r, y: d.y - d.r, width: d.r * 2, height: d.r * 2))
        }
        ctx.restoreGState()
    }

    /// Menu bar status item image: the template mark as NSBezierPath ovals,
    /// 18 x 18 pt, isTemplate so macOS tints it for light and dark menu bars.
    /// Drawn on demand at the screen's scale; nothing is loaded from disk.
    static func statusImage(description: String, points: CGFloat = 18) -> NSImage {
        let img = NSImage(size: NSSize(width: points, height: points), flipped: true) { rect in
            let s = rect.width / viewBox
            NSColor.black.setFill()
            for d in template.dots {
                NSBezierPath(ovalIn: NSRect(x: (d.x - d.r) * s, y: (d.y - d.r) * s,
                                            width: d.r * 2 * s, height: d.r * 2 * s)).fill()
            }
            return true
        }
        img.isTemplate = true
        img.accessibilityDescription = description
        return img
    }
}
