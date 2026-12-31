import QtQuick
import QtQuick.Effects

// Liquid glass: shows the frosted backdrop behind it (brightened a little, as if refracted),
// with a soft shadow, a top sheen and a bright specular edge. `backdrop` is the HUD's frosted
// wallpaper layer; without one it falls back to plain translucent white.
Item {
    id: g
    property Item backdrop: null
    property real radius: Theme.rL
    property color edge: Theme.glassEdge
    property real tint: 0.05                // white wash over the glass
    property bool shadow: true
    property real smoke: 0.42

    // where this panel sits on the backdrop (re-evaluated when anything along the way moves)
    readonly property rect area: {
        void (x + y + width + height + (parent ? parent.x + parent.y + parent.width : 0));
        if (!backdrop) return Qt.rect(0, 0, 0, 0);
        const p = g.mapToItem(backdrop, 0, 0);
        return Qt.rect(p.x, p.y, width, height);
    }

    RectangularShadow {
        visible: g.shadow
        anchors.fill: parent
        anchors.topMargin: 6
        radius: g.radius
        blur: 28
        spread: -4
        color: Qt.rgba(0, 0, 0, 0.35)
    }

    ShaderEffectSource {
        id: lens
        anchors.fill: parent
        visible: false
        sourceItem: g.backdrop
        sourceRect: g.area
        hideSource: false
    }
    Rectangle {
        id: shape
        anchors.fill: parent
        radius: g.radius
        visible: false
        layer.enabled: true
    }
    MultiEffect {
        visible: g.backdrop !== null
        anchors.fill: parent
        source: lens
        brightness: -0.04
        saturation: 0.3
        maskEnabled: true
        maskSource: shape
        maskThresholdMin: 0.5
        maskSpreadAtMin: 1
    }

    Rectangle {                                  // smoke, so text on the glass always reads
        anchors.fill: parent
        radius: g.radius
        color: Qt.rgba(0.03, 0.03, 0.05, g.smoke)
    }
    Rectangle {                                  // the wash, a touch brighter at the top
        anchors.fill: parent
        radius: g.radius
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.rgba(1, 1, 1, g.tint + 0.05) }
            GradientStop { position: 0.45; color: Qt.rgba(1, 1, 1, g.tint) }
            GradientStop { position: 1; color: Qt.rgba(1, 1, 1, g.tint * 0.6) }
        }
        border.width: 1
        border.color: g.edge
    }
    Rectangle {                                  // specular highlight along the top edge
        x: g.radius; y: 0.5
        width: parent.width - g.radius * 2; height: 1
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: "transparent" }
            GradientStop { position: 0.3; color: Theme.glassShine }
            GradientStop { position: 0.7; color: Qt.rgba(1, 1, 1, 0.3) }
            GradientStop { position: 1; color: "transparent" }
        }
    }
}
