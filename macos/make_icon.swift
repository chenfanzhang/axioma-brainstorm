// Generate AppIcon.icns using only macOS system frameworks.
// swift make_icon.swift /path/to/new/AppIcon.iconset /path/to/AppIcon.icns
import AppKit
import CoreGraphics

let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!
func color(_ rgb: Int, _ opacity: CGFloat = 1) -> CGColor {
    CGColor(colorSpace: sRGB, components: [
        CGFloat((rgb >> 16) & 255) / 255, CGFloat((rgb >> 8) & 255) / 255,
        CGFloat(rgb & 255) / 255, opacity
    ])!
}
func ramp(_ colors: [CGColor], _ stops: [CGFloat]) -> CGGradient {
    CGGradient(colorsSpace: sRGB, colors: colors as CFArray, locations: stops)!
}
func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x:x, y:y) }

// Standard icon artboard with 100 transparent units around the 824-unit tile.
// Use tangent-continuous shoulders instead of four circular arcs.
func tile() -> CGPath {
    let path = CGMutablePath()
    for i in 0..<4 {
        let a = CGFloat(i) * .pi / 2
        let c = cos(a), s = sin(a)
        func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            pt(512 + c*x - s*y, 512 + s*x + c*y)
        }
        if i == 0 { path.move(to:p(0,-412)) }
        path.addLine(to:p(136,-412))
        path.addCurve(to:p(329,-380), control1:p(233,-412), control2:p(287,-406))
        path.addCurve(to:p(380,-329), control1:p(350,-367), control2:p(367,-350))
        path.addCurve(to:p(412,-136), control1:p(406,-287), control2:p(412,-233))
        path.addLine(to:p(412,0))
    }
    path.closeSubpath()
    return path
}

// A single contour for the eight rays. Slightly wider arms on small icons
// keep the star legible when it occupies just 9 pixels in Finder.
func star(_ pixels: Int) -> CGPath {
    let shape = CGMutablePath()
    let half: CGFloat = pixels <= 16 ? 47 : (pixels <= 32 ? 40 : 34)
    let radius: CGFloat = pixels <= 32 ? 285 : 273
    let end: CGFloat = 16
    let root = half / tan(CGFloat.pi / 8)
    let settle = root + (pixels <= 32 ? 8 : 29)
    for i in 0..<8 {
        let angle = CGFloat(i) * .pi / 4
        func p(_ x: CGFloat, _ y: CGFloat, _ a: CGFloat) -> CGPoint {
            pt(512 + cos(a)*x - sin(a)*y, 512 + sin(a)*x + cos(a)*y)
        }
        if i == 0 { shape.move(to:p(settle,-half,angle)) }
        shape.addLine(to:p(radius-end,-half,angle))
        shape.addQuadCurve(to:p(radius,-half+end,angle), control:p(radius,-half,angle))
        shape.addLine(to:p(radius,half-end,angle))
        shape.addQuadCurve(to:p(radius-end,half,angle), control:p(radius,half,angle))
        shape.addLine(to:p(settle,half,angle))
        shape.addQuadCurve(to:p(settle,-half,angle + .pi/4), control:p(root,half,angle))
    }
    shape.closeSubpath()
    return shape
}

func render(_ pixels: Int) -> Data {
    let ctx = CGContext(data:nil, width:pixels, height:pixels, bitsPerComponent:8,
                        bytesPerRow:0, space:sRGB, bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(pixels) / 1024
    ctx.scaleBy(x:scale,y:scale)
    ctx.setShouldAntialias(true)
    let base = tile(), rays = star(pixels)
    func shadow(_ path: CGPath, _ depth: CGFloat, _ blur: CGFloat, _ tint: CGColor, _ fill: CGColor) {
        ctx.saveGState()
        ctx.setShadow(offset:CGSize(width:0,height:-depth*scale),blur:blur*scale,color:tint)
        ctx.setFillColor(fill)
        ctx.addPath(path)
        ctx.fillPath()
        ctx.restoreGState()
    }
    func glow(_ center: CGPoint, _ radius: CGFloat, _ rgb: Int, _ opacity: CGFloat) {
        ctx.drawRadialGradient(ramp([color(rgb,opacity),color(rgb,0)],[0,1]),
                               startCenter:center,startRadius:0,endCenter:center,endRadius:radius,options:[])
    }
    func line(_ path: CGPath, _ width: CGFloat, _ tint: CGColor) {
        ctx.setLineWidth(width)
        ctx.setStrokeColor(tint)
        ctx.addPath(path)
        ctx.strokePath()
    }

    shadow(base,13,23,color(0x031d18,0.26),color(0x136a53))
    ctx.saveGState()
    ctx.addPath(base)
    ctx.clip()
    ctx.drawLinearGradient(ramp([color(0x25896b),color(0x136a53),color(0x06483d)],[0,0.53,1]),
                           start:pt(397,930),end:pt(628,85),options:[.drawsBeforeStartLocation,.drawsAfterEndLocation])
    glow(pt(223,938),655,0x64e9c4,0.21)
    glow(pt(858,175),467,0x039980,0.16)
    if pixels >= 64 {
        line(base,14,color(0xe2fff5,0.065))
        line(base,5,color(0xe2fff5,0.17))
        ctx.saveGState()
        ctx.addPath(base)
        ctx.addRect(CGRect(x:0,y:0,width:1024,height:1024))
        ctx.setShadow(offset:CGSize(width:0,height:-5*scale),blur:12*scale,color:color(0xdafff0,0.48))
        ctx.setFillColor(color(0xe8fff3))
        ctx.fillPath(using:.evenOdd)
        ctx.restoreGState()
    }
    ctx.restoreGState()
    if pixels >= 64 {
        shadow(rays,8,16,color(0x042b24,0.31),color(0xe1f6ed))
        shadow(rays,3,3,color(0x082c27,0.19),color(0xffffff))
    }
    ctx.addPath(rays)
    ctx.clip()
    ctx.drawLinearGradient(ramp([color(0xffffff),color(0xffffff),color(0xe1f7ef)],[0,0.45,1]),
                           start:pt(420,789),end:pt(603,235),options:[.drawsBeforeStartLocation,.drawsAfterEndLocation])
    if pixels >= 64 { line(rays,4,color(0xffffff,0.66)) }
    let image = NSBitmapImageRep(cgImage:ctx.makeImage()!)
    return image.representation(using:.png, properties:[:])!
}

guard CommandLine.arguments.count == 3 else {
    fatalError("Usage: swift make_icon.swift AppIcon.iconset AppIcon.icns")
}
let set = URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true)
try FileManager.default.createDirectory(at:set,withIntermediateDirectories:true)
for side in [16,32,128,256,512] {
    for scale in [1,2] {
        let suffix = scale == 2 ? "@2x" : ""
        let name = "icon_\(side)x\(side)\(suffix).png"
        try render(side * scale).write(to:set.appendingPathComponent(name))
    }
}
let converter = Process()
converter.executableURL = URL(fileURLWithPath:"/usr/bin/iconutil")
converter.arguments = ["-c","icns","-o",CommandLine.arguments[2],set.path]
try converter.run()
converter.waitUntilExit()
exit(converter.terminationStatus)
