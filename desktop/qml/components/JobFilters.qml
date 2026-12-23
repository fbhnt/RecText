pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import ".."

Rectangle {
    id: strip
    objectName: "filterStrip"
    required property string currentFilter
    required property var counts
    signal picked(string key)

    readonly property var options: [
        { key: "all", label: "全部" },
        { key: "active", label: "待处理" },
        { key: "completed", label: "已完成" },
        { key: "failed", label: "需重试" }
    ]
    readonly property int selectedIndex: options.findIndex(option => option.key === currentFilter)
    readonly property int inset: 3
    readonly property real step: (width - inset) / options.length
    implicitHeight: 36
    radius: 8
    color: Theme.bgSubtle

    Item {
        id: selectionPlate
        objectName: "filterIndicator"
        // Animate in tab units so resizing cannot leave the highlight behind.
        property real lead: strip.selectedIndex
        property real trail: strip.selectedIndex
        Behavior on lead {
            NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
        }
        Behavior on trail {
            NumberAnimation { duration: Theme.motion + 50; easing.type: Easing.OutCubic }
        }
        x: strip.inset + Math.min(lead, trail) * strip.step
        y: strip.inset
        width: (1 + Math.abs(lead - trail)) * strip.step - strip.inset
        height: strip.height - strip.inset * 2

        Rectangle {
            y: 1
            width: parent.width
            height: parent.height
            radius: 6
            color: Theme.dark ? "#30000000" : "#12000000"
        }
        Rectangle {
            anchors.fill: parent
            radius: 6
            color: Theme.bgSurface
        }
    }

    Repeater {
        model: strip.options
        delegate: AbstractButton {
            id: tab
            required property int index
            required property var modelData
            objectName: "filter_" + modelData.key
            x: strip.inset + index * strip.step
            y: strip.inset
            width: strip.step - strip.inset
            height: selectionPlate.height
            checked: index === strip.selectedIndex
            text: modelData.label
            hoverEnabled: true
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            onClicked: strip.picked(modelData.key)

            property real emphasis: checked ? 1 : 0
            Behavior on emphasis {
                NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
            }
            background: Rectangle {
                radius: 6
                color: "transparent"
                border.width: tab.visualFocus ? 1 : 0
                border.color: Theme.accent
            }
            contentItem: Item {
                Row {
                    anchors.centerIn: parent
                    spacing: 6
                    scale: tab.down ? 0.96 : 1
                    Behavior on scale { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: tab.text
                        font.family: Theme.fontFamily
                        font.pixelSize: 14
                        font.weight: Font.Medium
                        color: Qt.tint(Theme.textSecondary, Qt.alpha(Theme.textPrimary, tab.hovered ? 1 : tab.emphasis))
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: strip.counts[tab.modelData.key] || 0
                        font.family: Theme.latin
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        color: Qt.tint(Theme.textMuted, Qt.alpha(Theme.accent, tab.emphasis))
                    }
                }
            }
        }
    }
}
