// Debug builds only: writes PNGs of this app's own visible windows (the open
// menu) so the look can be checked without screen-recording permission.
// Light appearance only: cacheDisplay draws the menu backdrop white, so dark
// mode (white text) cannot be judged this way.

#if DEBUG
import AppKit

enum DebugCapture {
    static func windows(to dir: String) {
        var n = 0
        for w in NSApp.windows where w.isVisible {
            guard let view = w.contentView?.superview ?? w.contentView else { continue }
            let rect = view.bounds
            guard rect.width > 40, rect.height > 40, let rep = view.bitmapImageRepForCachingDisplay(in: rect) else {
                continue
            }
            view.cacheDisplay(in: rect, to: rep)
            if let png = rep.representation(using: .png, properties: [:]) {
                n += 1
                try? png.write(to: URL(fileURLWithPath: dir + "/menu-\(n)-\(type(of: w)).png"))
            }
        }
    }
}
#endif
