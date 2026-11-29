// Turns MenuModel rows into native NSMenuItems that look like the system
// battery menu: bold header with a right-aligned value, grey secondary lines,
// separators, plain action rows. Attributed titles with tab stops, no custom views.

import AppKit

enum MenuRenderer {
    static let width: CGFloat = 280          // right edge of the value column
    static let statusColumn: CGFloat = 158   // left edge of "working" / "idle 3h"
    static let nameWidth: CGFloat = 146

    /// Same shape as before: update the existing items in place (an open menu
    /// redraws them); otherwise rebuild.
    static func fill(_ menu: NSMenu, rows: [Row], target: AppDelegate) {
        let checkmark = rows.contains(.startAtLogin(on: true))
        let fresh = rows.map { item(for: $0, target: target, checkmarkShown: checkmark) }
        let old = menu.items
        let sameShape = old.count == fresh.count && zip(old, fresh).allSatisfy {
            $0.isSeparatorItem == $1.isSeparatorItem && ($0.view == nil) == ($1.view == nil)
        }
        guard sameShape else {
            menu.removeAllItems()
            fresh.forEach { menu.addItem($0) }
            return
        }
        for (o, n) in zip(old, fresh) where !o.isSeparatorItem {
            o.title = n.title
            o.attributedTitle = n.attributedTitle
            if let v = n.view {
                n.view = nil
                o.view = v
            }
            o.image = n.image
            o.state = n.state
            o.isEnabled = n.isEnabled
            o.action = n.action
            o.target = n.target
            o.representedObject = n.representedObject
            o.keyEquivalent = n.keyEquivalent
            o.keyEquivalentModifierMask = n.keyEquivalentModifierMask
            o.toolTip = n.toolTip
            o.setAccessibilityLabel(n.accessibilityLabel())
        }
    }

    private static var bodyFont: NSFont { return NSFont.menuFont(ofSize: 0) }

    private static func tabs(_ stops: [NSTextTab]) -> NSParagraphStyle {
        let p = NSMutableParagraphStyle()
        p.tabStops = stops
        p.lineBreakMode = .byClipping
        return p
    }

    static func item(for row: Row, target: AppDelegate, checkmarkShown: Bool) -> NSMenuItem {
        switch row {
        case .header(let title, let value):
            // A disabled text item would be dimmed; the battery menu's header is
            // full-strength, so this one row is a small non-clickable view.
            let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            item.view = HeaderView(title: title, value: value, textStart: textStart(checkmarkShown: checkmarkShown))
            item.setAccessibilityLabel(value.isEmpty ? title : "\(title), monitor memory \(value)")
            return item

        case .line(let text):
            let s = NSAttributedString(string: text, attributes: [
                .font: bodyFont, .foregroundColor: NSColor.secondaryLabelColor,
            ])
            return info(s, accessibility: text)

        case .section(let title):
            if #available(macOS 14.0, *) {
                return NSMenuItem.sectionHeader(title: title)
            }
            let s = NSAttributedString(string: title, attributes: [
                .font: NSFont.systemFont(ofSize: NSFont.smallSystemFontSize, weight: .semibold),
                .foregroundColor: NSColor.secondaryLabelColor,
            ])
            return info(s, accessibility: title)

        case .session(let id, let name, let status, let ram, let working):
            let item = NSMenuItem(title: name, action: #selector(AppDelegate.openSession(_:)), keyEquivalent: "")
            item.target = target
            item.representedObject = id
            let shown = fit(name, font: bodyFont, width: nameWidth)
            // The name keeps the default colour so it turns white when highlighted.
            let s = NSMutableAttributedString(string: shown, attributes: [.font: bodyFont])
            s.append(NSAttributedString(string: "\t" + status + "\t" + ram, attributes: [
                .font: bodyFont, .foregroundColor: NSColor.secondaryLabelColor,
            ]))
            s.addAttribute(.paragraphStyle, value: tabs([
                NSTextTab(textAlignment: .left, location: statusColumn),
                NSTextTab(textAlignment: .right, location: width),
            ]), range: NSRange(location: 0, length: s.length))
            item.attributedTitle = s
            item.image = dot(working: working)
            item.toolTip = name
            item.setAccessibilityLabel("\(name), \(status), \(ram). Opens the dashboard on this session.")
            return item

        case .separator:
            return NSMenuItem.separator()

        case .openDashboard:
            let item = NSMenuItem(title: "Open Dashboard", action: #selector(AppDelegate.openDashboard(_:)),
                                  keyEquivalent: "d")
            item.keyEquivalentModifierMask = [.command]
            item.target = target
            return item

        case .startAtLogin(let on):
            let item = NSMenuItem(title: "Start at Login", action: #selector(AppDelegate.toggleLogin(_:)),
                                  keyEquivalent: "")
            item.state = on ? .on : .off
            item.target = target
            return item

        case .quit:
            let item = NSMenuItem(title: "Quit \(MenuModel.appName)", action: #selector(AppDelegate.quit(_:)),
                                  keyEquivalent: "q")
            item.keyEquivalentModifierMask = [.command]
            item.target = target
            return item
        }
    }

    /// A disabled information row. Explicit colours keep it readable (not dimmed).
    private static func info(_ title: NSAttributedString, accessibility: String) -> NSMenuItem {
        let item = NSMenuItem(title: title.string, action: nil, keyEquivalent: "")
        item.attributedTitle = title
        item.isEnabled = false
        item.setAccessibilityLabel(accessibility)
        return item
    }

    /// Shortens `text` with an ellipsis until it fits `width` points.
    static func fit(_ text: String, font: NSFont, width: CGFloat) -> String {
        let attrs: [NSAttributedString.Key: Any] = [.font: font]
        if (text as NSString).size(withAttributes: attrs).width <= width { return text }
        var n = text.count
        while n > 1 {
            n -= 1
            let t = Format.truncate(text, maxChars: n)
            if (t as NSString).size(withAttributes: attrs).width <= width { return t }
        }
        return Format.truncate(text, maxChars: 1)
    }

    /// Where plain menu text starts, so the header view lines up with the rows.
    /// macOS 26 (measured): 16.5 pt, or 24 pt while a checkmark is shown (Start
    /// at Login on). Older releases always keep the checkmark column (about 21 pt,
    /// not measured here).
    static func textStart(checkmarkShown: Bool) -> CGFloat {
        if #available(macOS 26.0, *) { return checkmarkShown ? 24 : 16.5 }
        return 21
    }

    /// Rows with a state dot start their text this much further right.
    static let imageColumn: CGFloat = 16

    private static var dots: [Bool: NSImage] = [:]

    /// Small state dot: green when working, grey when idle.
    static func dot(working: Bool) -> NSImage {
        if let img = dots[working] { return img }
        let img = NSImage(size: NSSize(width: 10, height: 10), flipped: false) { rect in
            (working ? NSColor.systemGreen : NSColor.tertiaryLabelColor).setFill()
            NSBezierPath(ovalIn: rect.insetBy(dx: 1, dy: 1)).fill()
            return true
        }
        img.accessibilityDescription = working ? "working" : "idle"
        dots[working] = img
        return img
    }
}

/// Bold title on the left, grey value right-aligned with the RAM column.
/// Offsets measured on macOS 26: a menu item view sits 0.5 pt in from the
/// window edge and a label draws its text 2 pt inside its frame.
final class HeaderView: NSView {
    init(title: String, value: String, textStart: CGFloat) {
        let font = NSFont.menuFont(ofSize: 0)
        let height: CGFloat = 22
        let labelPad: CGFloat = 2.5
        let right = textStart + MenuRenderer.imageColumn + MenuRenderer.width + labelPad
        super.init(frame: NSRect(x: 0, y: 0, width: right + 8, height: height))
        let t = NSTextField(labelWithString: title)
        t.font = NSFont.boldSystemFont(ofSize: font.pointSize)
        t.textColor = .labelColor
        t.sizeToFit()
        t.frame.origin = NSPoint(x: textStart - labelPad, y: (height - t.frame.height) / 2)
        addSubview(t)
        let v = NSTextField(labelWithString: value)
        v.font = font
        v.textColor = .secondaryLabelColor
        v.alignment = .right
        v.sizeToFit()
        v.frame.origin = NSPoint(x: right - v.frame.width, y: (height - v.frame.height) / 2)
        addSubview(v)
        setAccessibilityElement(true)
        setAccessibilityRole(.staticText)
        setAccessibilityLabel(value.isEmpty ? title : "\(title), monitor memory \(value)")
    }

    required init?(coder: NSCoder) { return nil }
}
