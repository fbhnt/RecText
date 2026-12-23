import QtQuick
import ".."

Rectangle {
    id: root
    property bool dragging: false
    readonly property string dragPrompt: "松开鼠标即可导入"
    signal pickFiles()
    signal pickFolder()
    implicitWidth: 400
    implicitHeight: content.implicitHeight + 72
    radius: 8
    color: Theme.bgSurface
    border.width: 1
    border.color: Theme.borderStrong

    // Only drag transitions should animate; palette changes are immediate.
    states: State {
        name: "dragging"
        when: root.dragging
        PropertyChanges { target: root; border.color: Theme.accent }
        PropertyChanges { target: iconBackground; color: Theme.brand }
        PropertyChanges { target: dropIcon; color: "#FFFFFF" }
    }
    transitions: Transition {
        ColorAnimation { duration: Theme.fast }
    }

    component Waveform: Row {
        anchors.verticalCenter: parent.verticalCenter
        spacing: 4
        opacity: root.dragging ? 1 : 0.48
        Behavior on opacity { NumberAnimation { duration: Theme.fast } }

        Repeater {
            model: [6, 10, 6, 16, 24, 12, 8, 18, 32, 22, 12, 16, 8]
            Rectangle {
                required property int index
                required property int modelData
                anchors.verticalCenter: parent.verticalCenter
                width: 3
                height: modelData
                radius: 1.5
                color: Theme.accent
                opacity: 0.18 + index * 0.05
            }
        }
    }

    Column {
        id: content
        anchors.centerIn: parent
        width: parent.width
        spacing: 18

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 14

            Waveform {}
            Rectangle {
                id: iconBackground
                width: 58
                height: 58
                radius: 16
                color: Theme.accentSoft
                border.color: Theme.accentBorder

                UiIcon {
                    id: dropIcon
                    objectName: "dropIcon"
                    anchors.centerIn: parent
                    glyph: root.dragging ? "download" : "upload"
                    size: 28
                    color: Theme.accent
                }
            }
            Waveform { layoutDirection: Qt.RightToLeft }
        }

        Text {
            objectName: "dropTitle"
            width: parent.width
            text: root.dragging ? root.dragPrompt : "拖入音视频或文件夹"
            font.family: Theme.fontFamily
            font.pixelSize: 23
            font.weight: Font.DemiBold
            color: root.dragging ? Theme.accent : Theme.textPrimary
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 12

            PillButton {
                text: "选择文件"
                glyph: "file-plus-2"
                variant: "primary"
                h: 40
                width: folderButton.implicitWidth
                onClicked: root.pickFiles()
            }

            PillButton {
                id: folderButton
                text: "导入文件夹"
                glyph: "folder-plus"
                variant: "secondary"
                h: 40
                padX: 16
                onClicked: root.pickFolder()
            }
        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 14

            component FormatGroup: Row {
                required property string glyph
                required property string formats
                spacing: 5
                UiIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    glyph: parent.glyph
                    size: 15
                    color: Theme.textMuted
                }
                Text {
                    text: parent.formats
                    font.family: Theme.latin
                    font.pixelSize: 13
                    color: Theme.textMuted
                }
            }

            FormatGroup { glyph: "video"; formats: "MP4 · MKV · MOV" }
            FormatGroup { glyph: "music-2"; formats: "MP3 · WAV · M4A · FLAC" }
        }
    }
}
