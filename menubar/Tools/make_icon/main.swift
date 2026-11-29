// Build-time only (scripts/build_menubar.sh): writes the app icon PNGs for
// `iconutil` from the colour mark in Sources/Logo.swift (ADR-016, WP-12).
// CoreGraphics + ImageIO only; never part of the app binary.
//
//   make_icon <out.iconset>   (source: menubar/Tools/make_icon/main.swift)
//
// macOS icon grid on a 1024 canvas: rounded square 824 x 824 at (100, 100),
// corner radius 185, ground #070B16; the colour mark's bounding box centred,
// its larger side at 68% of the square's width (shape unchanged, only scaled).

import AppKit
import ImageIO

let sizes: [(name: String, pixels: Int)] = [
    ("icon_16x16", 16), ("icon_16x16@2x", 32),
    ("icon_32x32", 32), ("icon_32x32@2x", 64),
    ("icon_128x128", 128), ("icon_128x128@2x", 256),
    ("icon_256x256", 256), ("icon_256x256@2x", 512),
    ("icon_512x512", 512), ("icon_512x512@2x", 1024),
]

func render(pixels: Int) -> CGImage? {
    let space = CGColorSpace(name: CGColorSpace.sRGB)!
    guard let ctx = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8, bytesPerRow: 0,
                              space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        return nil
    }
    let s = CGFloat(pixels) / 1024
    ctx.setShouldAntialias(true)
    ctx.interpolationQuality = .high
    // y-down canvas, 1024 units.
    ctx.translateBy(x: 0, y: CGFloat(pixels))
    ctx.scaleBy(x: s, y: -s)

    let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
    ctx.addPath(CGPath(roundedRect: tile, cornerWidth: 185, cornerHeight: 185, transform: nil))
    ctx.setFillColor(Logo.ground)
    ctx.fillPath()

    let mark = Logo.colour
    let box = Logo.bounds(mark)                            // viewBox units
    let scale = 0.68 * tile.width / max(box.width, box.height)
    ctx.translateBy(x: tile.midX, y: tile.midY)
    ctx.scaleBy(x: scale, y: scale)
    ctx.translateBy(x: -box.midX, y: -box.midY)
    Logo.draw(mark, in: ctx, monochrome: false)
    return ctx.makeImage()
}

let args = CommandLine.arguments
guard args.count == 2 else {
    FileHandle.standardError.write("usage: make_icon <out.iconset>\n".data(using: .utf8)!)
    exit(2)
}
let dir = URL(fileURLWithPath: args[1], isDirectory: true)
do {
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
} catch {
    FileHandle.standardError.write("make_icon: cannot create \(dir.path)\n".data(using: .utf8)!)
    exit(1)
}
for (name, px) in sizes {
    let url = dir.appendingPathComponent(name + ".png") as CFURL
    guard let img = render(pixels: px),
          let dest = CGImageDestinationCreateWithURL(url, "public.png" as CFString, 1, nil) else {
        FileHandle.standardError.write("make_icon: render failed for \(name)\n".data(using: .utf8)!)
        exit(1)
    }
    CGImageDestinationAddImage(dest, img, nil)
    if !CGImageDestinationFinalize(dest) {
        FileHandle.standardError.write("make_icon: write failed for \(name)\n".data(using: .utf8)!)
        exit(1)
    }
}
