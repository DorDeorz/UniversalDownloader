import SwiftUI

extension View {
    /// Liquid Glass on iOS 26 and newer; the flat colour on older iPhones.
    ///
    /// Only the outer shapes are glass. What lies on them (`inset`) is a plain
    /// tint, since glass on glass is hard to read.
    @ViewBuilder
    func glass(_ color: String, in shape: some Shape, tint: Color? = nil, interactive: Bool = false) -> some View {
        #if compiler(>=6.2)
        if #available(iOS 26, *) {
            glassEffect(.regular.tint(tint).interactive(interactive), in: shape)
        } else {
            background(Color(color), in: shape)
        }
        #else
        background(Color(color), in: shape)
        #endif
    }

    @ViewBuilder
    func inset(in shape: some Shape) -> some View {
        if #available(iOS 26, *) {
            background(Color.primary.opacity(0.08), in: shape)
        } else {
            background(Color("Field"), in: shape)
        }
    }
}

/// Orbida's colours, softly behind the glass so that it has something to bend.
struct Backdrop: View {
    var body: some View {
        ZStack {
            Color("Background")
            if #available(iOS 26, *) {
                GeometryReader { space in
                    let side = space.size.width
                    Circle().fill(Color("AccentColor").opacity(0.55))
                        .frame(width: side).position(x: side * 0.95, y: side * 0.25)
                    Circle().fill(Color.pink.opacity(0.3))
                        .frame(width: side * 0.8).position(x: 0, y: side * 0.9)
                    Circle().fill(Color.cyan.opacity(0.22))
                        .frame(width: side * 0.9).position(x: side * 0.9, y: side * 1.7)
                }
                .blur(radius: 90)
            }
        }
        .ignoresSafeArea()
    }
}
