pragma Singleton
import QtQuick

QtObject {
    property bool dark: false

    // Surfaces
    readonly property color bgCanvas: dark ? "#141517" : "#F6F7F9"
    readonly property color bgSurface: dark ? "#1D1E22" : "#FFFFFF"
    readonly property color bgSubtle: dark ? "#292B30" : "#F2F4F7"
    readonly property color bgHover: dark ? "#36383E" : "#E9ECF1"
    readonly property color borderHairline: dark ? "#33353B" : "#E8EAF0"
    readonly property color borderStrong: dark ? "#474B55" : "#D7DBE3"
    readonly property color scrim: dark ? "#81050709" : "#52141B2A"

    // Text
    readonly property color textPrimary: dark ? "#F4F5F8" : "#1C202B"
    readonly property color textSecondary: dark ? "#C3C7D0" : "#50596B"
    readonly property color textMuted: dark ? "#9DA4B2" : "#697488"

    // Accent (FireRed crimson)
    readonly property color accent: dark ? "#FF718D" : "#D81E47"
    readonly property color brand: "#DC214B"
    readonly property color accentSoft: dark ? "#3E2530" : "#FFF0F3"
    readonly property color accentBorder: dark ? "#59F43F5E" : "#40E11D48"

    // Semantic
    readonly property color green: dark ? "#47D7A7" : "#07835E"
    readonly property color greenSoft: dark ? "#2410B981" : "#1810B981"
    readonly property color amber: dark ? "#FBBF24" : "#D97706"
    readonly property color amberSoft: dark ? "#24F59E0B" : "#1AF59E0B"
    readonly property color blue: dark ? "#60A5FA" : "#2563EB"
    readonly property color blueSoft: dark ? "#243B82F6" : "#163B82F6"
    readonly property color indigo: dark ? "#818CF8" : "#4F46E5"
    readonly property color indigoSoft: dark ? "#246366F1" : "#166366F1"

    readonly property string fontFamily: "Microsoft YaHei UI"
    readonly property string latin: "Segoe UI"
    readonly property int fast: 140
    readonly property int motion: 220
}
