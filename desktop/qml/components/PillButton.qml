import QtQuick
import QtQuick.Controls
import ".."

AbstractButton {
    id: root

    property string glyph: ""
    property string tip: ""
    property string variant: "secondary"
    property int h: 36
    property int padX: 13
    property int radiusVal: 7
    property int fontSize: 14
    property int iconSize: 18
    property bool disabled: false

    readonly property bool solid: variant === "primary" || variant === "destructive" || variant === "success"
    readonly property bool ghost: variant === "ghost" || variant === "danger" || variant === "close"
    readonly property color ink: solid ? "#FFFFFF"
                               : variant === "danger" || variant === "accent" ? Theme.accent
                               : ghost ? Theme.textSecondary : Theme.textPrimary

    implicitHeight: h
    implicitWidth: text
                   ? Math.max(h, content.implicitWidth + padX * 2)
                   : h
    enabled: !disabled
    hoverEnabled: true
    opacity: enabled ? 1 : 0.44

    Behavior on opacity { NumberAnimation { duration: Theme.fast } }
    HoverHandler { cursorShape: Qt.PointingHandCursor }

    Accessible.name: tip || text
    ToolTip.visible: enabled && hovered && !!tip && !pressed
    ToolTip.delay: 540
    ToolTip.text: tip

    background: Rectangle {
        radius: root.radiusVal
        color: root.variant === "success" ? Theme.green
             : root.solid ? Theme.brand
             : root.variant === "accent" ? Theme.accentSoft
             : root.ghost ? "transparent" : Theme.bgSurface
        border.width: root.visualFocus ? 2 : root.variant === "secondary" ? 1 : 0
        border.color: root.visualFocus ? Theme.accent : Theme.borderStrong
        scale: root.down ? 0.97 : 1
        Behavior on scale {
            NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
        }

        Rectangle {
            anchors.fill: parent
            anchors.margins: parent.border.width
            radius: Math.max(0, parent.radius - 1)
            color: root.variant === "close" || root.variant === "danger" ? Theme.accentSoft
                 : root.solid ? "#35000000" : Theme.bgHover
            opacity: root.pressed ? 1 : root.hovered ? (root.solid ? 0.7 : 1) : 0
            Behavior on opacity {
                NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic }
            }
        }
    }

    contentItem: Item {
        Row {
            id: content
            anchors.centerIn: parent
            spacing: root.text && root.glyph ? 7 : 0

            UiIcon {
                visible: !!root.glyph
                glyph: root.glyph
                size: root.iconSize
                color: root.variant === "close" ? Theme.accent : root.ink
                anchors.verticalCenter: parent.verticalCenter
            }

            Text {
                visible: !!root.text
                text: root.text
                font.family: Theme.fontFamily
                font.pixelSize: root.fontSize
                font.weight: root.solid ? Font.DemiBold : Font.Medium
                color: root.ink
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
