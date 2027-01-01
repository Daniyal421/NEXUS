pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Visual tokens matched to tide-island: SF-style greys, Iosevka (or Inter) for text, JetBrainsMono Nerd Font for icons.
// With ui.adaptive_colors on, the accents and surfaces follow the wallpaper:
// palette.py picks colours that contrast with the strip behind the top bar.
Singleton {
    id: theme

    // ── adaptive palette ──
    readonly property bool adaptive: Backend.adaptiveColors && pal.ok === true
    property var pal: ({ ok: false })
    readonly property string wallpaper: pal.path ? "file://" + pal.path : ""   // the HUD frosts it
    readonly property string _script: Qt.resolvedUrl("palette.py").toString().replace("file://", "")
    Process {
        id: probe
        command: ["python3", "-I", theme._script]
        running: Backend.adaptiveColors
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const v = JSON.parse(text);
                    if (v.ok !== theme.pal.ok || v.accent !== theme.pal.accent || v.mode !== theme.pal.mode || v.path !== theme.pal.path)
                        theme.pal = v;
                } catch (e) {}
            }
        }
    }
    function refreshPalette() { if (!probe.running) probe.running = true; else repoll.restart(); }
    Timer { id: repoll; interval: 400; onTriggered: theme.refreshPalette() }
    Timer { interval: 30000; repeat: true; running: Backend.adaptiveColors; onTriggered: theme.refreshPalette() }
    // awww rewrites a small cache file on every wallpaper change: watch it for instant re-tints
    property string _wallCache: ""
    Process {
        command: ["sh", "-c", "ls -1t \"${XDG_CACHE_HOME:-$HOME/.cache}\"/awww/*/* 2>/dev/null | head -n1"]
        running: Backend.adaptiveColors
        stdout: StdioCollector { onStreamFinished: theme._wallCache = text.trim() }
    }
    FileView {
        path: theme._wallCache
        watchChanges: theme._wallCache !== ""
        onFileChanged: repoll.restart()
    }

    readonly property color black: "#000000"
    readonly property color card: "#000000"
    readonly property color module: adaptive ? "#1cffffff" : "#1c1c1e"
    readonly property color moduleHover: adaptive ? "#2affffff" : "#2c2c2e"
    readonly property color moduleActive: adaptive ? "#38ffffff" : "#3a3a3d"
    readonly property color hairline: "#1effffff"
    // glass modules, as in the island's control centre: translucent white over the tinted surface
    // HUD panels: a faint wash of the accent with a hairline of it as the rim
    readonly property color glass: alpha(accent, 0.055)
    readonly property color glassHover: alpha(accent, 0.12)
    readonly property color glassRim: alpha(accent, 0.26)
    readonly property color inputFill: alpha(accent, 0.05)
    readonly property color inputRim: alpha(accent, 0.38)
    readonly property int rL: 14            // panels and big cards
    readonly property int rM: 10            // cards
    readonly property int rS: 7             // chips and small rows
    readonly property int gap: 12
    readonly property color textPrimary: "#f5f5f7"
    readonly property color textSecondary: "#b3ffffff"
    readonly property color textTertiary: "#80ffffff"
    readonly property color accent: adaptive ? pal.accent : (Backend.accent !== "" ? Backend.accent : "#0a84ff")
    readonly property color accent2: adaptive ? pal.accent2 : "#bf5af2"
    readonly property color accentSoft: adaptive ? pal.accent3 : "#73d4ff"
    function alpha(c, a) { return Qt.rgba(c.r, c.g, c.b, a); }

    // surfaces tuned to stand out from what is behind them
    readonly property bool lightBackdrop: adaptive && pal.mode === "light"
    readonly property color surfaceTop: lightBackdrop ? "#1d1d23" : "#111116"
    readonly property color surfaceMid: lightBackdrop ? "#121216" : "#08080b"
    readonly property color surfaceBottom: lightBackdrop ? "#0b0b0e" : "#030304"
    readonly property real rimAlpha: adaptive ? (lightBackdrop ? 0.14 : 0.28) : 0.12
    readonly property real highlightAlpha: lightBackdrop ? 0.35 : 0.6
    readonly property color green: "#34c759"
    readonly property color yellow: "#ffcc00"
    readonly property color red: "#ff3b30"
    readonly property color redSoft: "#ff7c72"

    // Inter (bundled in fonts/, SIL Open Font License) is the fallback text face; numbers use tabular figures
    // one file per weight: Qt doesn't apply font.weight to a variable font loaded by FontLoader
    property FontLoader _inter: FontLoader { source: Qt.resolvedUrl("fonts/Inter-Regular.ttf") }
    property FontLoader _interLight: FontLoader { source: Qt.resolvedUrl("fonts/Inter-Light.ttf") }
    property FontLoader _interMedium: FontLoader { source: Qt.resolvedUrl("fonts/Inter-Medium.ttf") }
    property FontLoader _interSemiBold: FontLoader { source: Qt.resolvedUrl("fonts/Inter-SemiBold.ttf") }
    property FontLoader _interBold: FontLoader { source: Qt.resolvedUrl("fonts/Inter-Bold.ttf") }
    // Iosevka when it's installed (ttc-iosevka); otherwise the bundled Inter
    readonly property bool hasIosevka: Qt.fontFamilies().indexOf("Iosevka") >= 0
    readonly property string font: hasIosevka ? "Iosevka"
        : _inter.status === FontLoader.Ready ? _inter.name : "Adwaita Sans"
    readonly property string mono: "JetBrainsMono Nerd Font"      // code and icons

    // ── HUD ──
    readonly property color hudBg: "#eb08090b"                      // behind everything when there's no wallpaper
    readonly property color hudPanel: Qt.rgba(1, 1, 1, 0.035)
    // liquid glass
    readonly property color glassFill: Qt.rgba(1, 1, 1, 0.07)
    readonly property color glassEdge: Qt.rgba(1, 1, 1, 0.16)
    readonly property color glassShine: Qt.rgba(1, 1, 1, 0.55)
    readonly property color hudLine: alpha(accent, 0.55)            // frames and ticks
    readonly property color hudLineSoft: alpha(accent, 0.2)
    readonly property color hudText: Qt.tint("#eaf6ff", alpha(accent, 0.18))
    readonly property color hudDim: alpha(Qt.tint("#eaf6ff", alpha(accent, 0.3)), 0.55)
    readonly property color amber: "#ffb340"
    readonly property real wide: 2.4                                   // letter spacing for HUD labels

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
    readonly property string iPause: "\uf04c"
    readonly property string iPlay: "\uf04b"
    readonly property string iBook: "\uf02d"
    readonly property string iTrash: "\uf1f8"
    readonly property string iPin: "\uf08d"
    readonly property string iFile: "\uf15b"
    readonly property string iImage: "\uf03e"
    readonly property string iUpload: "\uf093"
    readonly property string iEye: "\uf06e"
    readonly property string iEyeOff: "\uf070"
    readonly property string iEdit: "\uf040"
    readonly property string iRobot: "\uf0e7"
    readonly property string iPhone: "\uf10b"
    readonly property string iMoon: "\uf186"
    readonly property string iPanel: "\uf0c9"
    readonly property string iHeart: "\uf004"
    readonly property string iUser: "\uf007"
    readonly property string iBack: "\uf053"
    readonly property string iSpark: "\uf0d0"
    readonly property string iWave: "\uf8f1"
}
