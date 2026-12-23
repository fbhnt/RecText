import QtQuick
import QtQuick.Controls
import ".."

Item {
    id: section
    objectName: "settingsSection"
    required property Flickable viewport
    required property string expandedKey
    property alias title: header.text
    property alias expanded: header.checked
    default property alias content: fields.data

    width: parent.width
    implicitHeight: header.height + body.height
    property real reveal: expanded ? 1 : 0
    Behavior on reveal {
        NumberAnimation { id: motion; duration: Theme.motion; easing.type: Easing.InOutCubic }
    }

    // Follow the expanding bottom edge without scrolling the header out of view.
    onHeightChanged: {
        if (!expanded || !motion.running)
            return
        const offset = Math.min(y, y + height - viewport.height)
        if (offset > viewport.contentY)
            viewport.contentY = offset
    }

    AbstractButton {
        id: header
        x: -8
        width: parent.width + 16
        height: 38
        horizontalPadding: 8
        checkable: true
        checked: bridge.settings[section.expandedKey] === true
        onToggled: bridge.updateSettings({ [section.expandedKey]: checked })
        hoverEnabled: true
        HoverHandler { cursorShape: Qt.PointingHandCursor }

        background: Rectangle {
            radius: 6
            color: "transparent"
            border.width: header.visualFocus ? 1 : 0
            border.color: Theme.accent

            Rectangle {
                anchors.fill: parent
                anchors.margins: parent.border.width
                radius: parent.radius
                color: header.down ? Theme.bgHover : Theme.bgSubtle
                opacity: header.hovered || header.down ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.fast } }
            }
        }
        contentItem: Item {
            Text {
                anchors.left: parent.left
                anchors.right: arrow.left
                anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                text: header.text
                font.family: Theme.fontFamily
                font.pixelSize: 14
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                elide: Text.ElideRight
            }
            UiIcon {
                id: arrow
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                glyph: "chevron-down"
                size: 18
                color: Theme.textSecondary
                rotation: (section.reveal - 1) * 90
            }
        }
    }

    Item {
        id: body
        anchors.top: header.bottom
        width: parent.width
        height: Math.round(fields.implicitHeight * section.reveal)
        clip: true
        visible: height > 0
        enabled: section.expanded
        opacity: section.reveal

        Column {
            id: fields
            width: parent.width
            y: Math.round((section.reveal - 1) * 8)
            spacing: 10
            topPadding: 4
            bottomPadding: 8
        }
    }
}
