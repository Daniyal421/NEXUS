import QtQuick
import Quickshell
import QtQuick.Shapes
import Quickshell.Widgets

// Backdrop for the capsule, the card and the sidebar (same look as the cooked
// tide-island): a deep gradient, two slowly drifting accent glows, a glass
// highlight on the top edge and a rim, all clipped to the rounded shape.
// With ui.adaptive_colors off it is plain matte black like before.
Item {
    id: surf

    property real radius: 26
    property real intensity: 1          // how strongly the accent glows show (0 = none)
    readonly property bool tinted: Theme.adaptive && intensity > 0

    property bool live: QsWindow.window ? QsWindow.window.visible : false                // false while its window is hidden (see Orb.live)
    property real drift: 0
    SequentialAnimation on drift {
        running: surf.live && surf.visible && surf.tinted && Theme.motion > 0.5
        loops: Animation.Infinite
        NumberAnimation { to: 1; duration: 9000; easing.type: Easing.InOutSine }
        NumberAnimation { to: 0; duration: 9000; easing.type: Easing.InOutSine }
    }

    ClippingRectangle {
        anchors.fill: parent
        radius: surf.radius
        color: Theme.adaptive ? Theme.surfaceBottom : Theme.card

        Rectangle {
            anchors.fill: parent
            visible: Theme.adaptive
            gradient: Gradient {
                GradientStop { position: 0.0; color: Theme.surfaceTop }
                GradientStop { position: 0.55; color: Theme.surfaceMid }
                GradientStop { position: 1.0; color: Theme.surfaceBottom }
            }
        }

        // Shapes don't repaint when only their gradient colours change, so the
        // glows are rebuilt whenever the accents do (the model is the key).
        Repeater {
            model: surf.tinted ? [String(Theme.accent) + String(Theme.accent2)] : []
            delegate: Item {
                width: surf.width
                height: surf.height
                opacity: Math.min(1, surf.intensity)

                Shape {
                    id: blobA
                    readonly property real r: Math.max(180, Math.max(surf.width, surf.height) * 0.62)
                    width: r * 2; height: r * 2
                    x: -r + surf.width * (0.08 + 0.14 * surf.drift)
                    y: -r + surf.height * (0.02 + 0.08 * surf.drift)
                    preferredRendererType: Shape.CurveRenderer
                    ShapePath {
                        strokeWidth: -1
                        fillGradient: RadialGradient {
                            centerX: blobA.r; centerY: blobA.r; centerRadius: blobA.r
                            focalX: blobA.r; focalY: blobA.r
                            GradientStop { position: 0.0; color: Theme.alpha(Theme.accent, 0.34) }
                            GradientStop { position: 0.45; color: Theme.alpha(Theme.accent, 0.11) }
                            GradientStop { position: 1.0; color: Theme.alpha(Theme.accent, 0) }
                        }
                        PathRectangle { x: 0; y: 0; width: blobA.width; height: blobA.height }
                    }
                }

                Shape {
                    id: blobB
                    readonly property real r: Math.max(160, Math.max(surf.width, surf.height) * 0.55)
                    width: r * 2; height: r * 2
                    x: -r + surf.width * (0.92 - 0.12 * surf.drift)
                    y: -r + surf.height * (1.0 - 0.1 * (1 - surf.drift))
                    preferredRendererType: Shape.CurveRenderer
                    ShapePath {
                        strokeWidth: -1
                        fillGradient: RadialGradient {
                            centerX: blobB.r; centerY: blobB.r; centerRadius: blobB.r
                            focalX: blobB.r; focalY: blobB.r
                            GradientStop { position: 0.0; color: Theme.alpha(Theme.accent2, 0.26) }
                            GradientStop { position: 0.5; color: Theme.alpha(Theme.accent2, 0.08) }
                            GradientStop { position: 1.0; color: Theme.alpha(Theme.accent2, 0) }
                        }
                        PathRectangle { x: 0; y: 0; width: blobB.width; height: blobB.height }
                    }
                }
            }
        }

        // glass highlight along the top edge
        Rectangle {
            visible: Theme.adaptive
            x: surf.radius * 0.6
            y: 0
            width: parent.width - surf.radius * 1.2
            height: 1
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: "transparent" }
                GradientStop { position: 0.5; color: Qt.rgba(1, 1, 1, Theme.highlightAlpha) }
                GradientStop { position: 1.0; color: "transparent" }
            }
        }
    }

    // rim
    Rectangle {
        anchors.fill: parent
        radius: surf.radius
        color: "transparent"
        border.width: 1
        border.color: Theme.adaptive ? Qt.rgba(1, 1, 1, Theme.rimAlpha) : Theme.hairline
    }
}
