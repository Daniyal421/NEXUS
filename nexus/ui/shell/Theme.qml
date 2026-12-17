pragma Singleton

import QtQuick
import Quickshell

// Visual tokens matched to tide-island: matte black capsules, SF-style greys,
// the system blue accent and JetBrainsMono Nerd Font throughout.
Singleton {
    readonly property color black: "#000000"
    readonly property color card: "#000000"
    readonly property color module: "#1c1c1e"
    readonly property color moduleHover: "#2c2c2e"
    readonly property color moduleActive: "#3a3a3d"
    readonly property color hairline: "#1effffff"
    readonly property color textPrimary: "#f5f5f7"
    readonly property color textSecondary: "#9da0a8"
    readonly property color textTertiary: "#63656c"
    readonly property color accent: Backend.accent !== "" ? Backend.accent : "#0a84ff"
    readonly property color accentSoft: "#73d4ff"
    readonly property color green: "#34c759"
    readonly property color yellow: "#ffcc00"
    readonly property color red: "#ff3b30"
    readonly property color redSoft: "#ff7c72"

    readonly property string font: "JetBrainsMono Nerd Font"

    // Same geometry as the island so the two read as one family.
    readonly property int capsuleHeight: 38
    readonly property int capsuleTop: 4
    readonly property int edgeMargin: 12

    readonly property real motion: Backend.reduceMotion ? 0.01 : 1.0
    readonly property int morph: Math.round(420 * motion)
    readonly property int fast: Math.round(160 * motion)
    readonly property int medium: Math.round(260 * motion)

    // Nerd Font glyphs
    readonly property string iMic: "\uf130"
    readonly property string iMicOff: "\uf131"
    readonly property string iSend: "\uf1d8"
    readonly property string iClose: "\uf00d"
    readonly property string iCheck: "\uf00c"
    readonly property string iStop: "\uf04d"
    readonly property string iPlus: "\uf067"
    readonly property string iSearch: "\uf002"
    readonly property string iWarn: "\uf071"
    readonly property string iBolt: "\uf0e7"
    readonly property string iChevron: "\uf054"
    readonly property string iGear: "\uf013"
    readonly property string iChat: "\uf075"
    readonly property string iList: "\uf03a"
    readonly property string iPulse: "\uf21e"
    readonly property string iPanel: "\uf0c9"
}
