import QtQuick
import ".."

Item {
    id: root
    property string label: ""
    property string description: ""
    property bool checked: false
    signal toggled(bool value)

    implicitHeight: 46
    width: parent ? parent.width : 300

    Row {
        anchors.fill: parent
        spacing: 12

        Column {
            width: parent.width - 52
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2

            Text {
                text: root.label
                font.family: Theme.fontFamily
                font.pixelSize: 13
                font.weight: Font.Medium
                color: Theme.textPrimary
                elide: Text.ElideRight
                width: parent.width
            }
            Text {
                text: root.description
                font.family: Theme.fontFamily
                font.pixelSize: 12
                color: Theme.textMuted
                elide: Text.ElideRight
                width: parent.width
            }
        }

        Rectangle {
            id: track
            width: 40
            height: 22
            radius: 11
            anchors.verticalCenter: parent.verticalCenter
            color: root.checked ? Theme.accent : (Theme.dark ? "#334155" : "#CBD5E1")
            Behavior on color { ColorAnimation { duration: 150 } }

            Rectangle {
                width: 18
                height: 18
                radius: 9
                y: 2
                x: root.checked ? 20 : 2
                color: "#FFFFFF"
                Behavior on x { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
            }
        }
    }

    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: root.toggled(!root.checked)
    }
}
