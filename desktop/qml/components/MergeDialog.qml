import QtQuick
import QtQuick.Controls
import ".."

AnimatedDialog {
    id: root
    objectName: "mergeDialog"
    width: Math.min(760, parent.width - 64)
    height: Math.min(640, parent.height - 64)
    property int blankLines: 2
    property bool includeTitle: false
    property bool includeDivider: false
    property string mergedText: ""
    property int mergedCount: 0
    property int mergedChars: 0
    property string suggestedName: "合并文案.txt"
    property string autoExportDir: ""

    function refreshPreview() {
        bridge.requestMergedPreview(root.blankLines, root.includeTitle, root.includeDivider)
    }

    Connections {
        target: bridge
        function onMergedPreviewReady(res) {
            if (!root.visible) return
            root.mergedText = res.text || ""
            root.mergedCount = res.count || 0
            root.mergedChars = res.charCount || 0
            root.suggestedName = res.suggestedName || "合并文案.txt"
            root.autoExportDir = res.autoExportDir || ""
        }
        function onSettingsChanged() {
            if (root.visible) root.refreshPreview()
        }
    }

    onAboutToShow: refreshPreview()
    onBlankLinesChanged: if (visible) refreshPreview()
    onIncludeTitleChanged: if (visible) refreshPreview()
    onIncludeDividerChanged: if (visible) refreshPreview()

    contentItem: Item {
        Column {
            anchors.fill: parent

            // Header
            Item {
                width: parent.width
                height: 64
                Column {
                    anchors.left: parent.left; anchors.leftMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Text {
                        text: "合并文案为单个文档"
                        font.family: Theme.fontFamily
                        font.pixelSize: 16
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        text: "已合并 " + root.mergedCount + " 篇完成文案  ·  共 " + root.mergedChars + " 字"
                        font.family: Theme.fontFamily
                        font.pixelSize: 12
                        color: Theme.textMuted
                    }
                }
                PillButton {
                    anchors.right: parent.right; anchors.rightMargin: 18
                    anchors.verticalCenter: parent.verticalCenter
                    text: "关闭"
                    variant: "ghost"
                    h: 30; padX: 10
                    onClicked: root.close()
                }
                Rectangle {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                    height: 1; color: Theme.borderHairline
                }
            }

            // Options bar
            Rectangle {
                width: parent.width
                height: 54
                color: Theme.bgCanvas

                Rectangle {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                    height: 1; color: Theme.borderHairline
                }

                Row {
                    anchors.left: parent.left; anchors.leftMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 20

                    // Blank line stepper
                    Row {
                        spacing: 8
                        anchors.verticalCenter: parent.verticalCenter
                        Text {
                            text: "文案之间空行"
                            font.family: Theme.fontFamily
                            font.pixelSize: 12
                            font.weight: Font.Medium
                            color: Theme.textSecondary
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Rectangle {
                            height: 30
                            width: 104
                            radius: 6
                            color: Theme.bgSurface
                            border.width: 1
                            border.color: Theme.borderHairline
                            anchors.verticalCenter: parent.verticalCenter

                            Row {
                                anchors.fill: parent
                                Rectangle {
                                    width: 30; height: 28; radius: 8
                                    color: minusMa.containsMouse ? Theme.bgSubtle : "transparent"
                                    Text { anchors.centerIn: parent; text: "−"; font.pixelSize: 15; color: Theme.textPrimary }
                                    MouseArea {
                                        id: minusMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: if (root.blankLines > 0) root.blankLines -= 1
                                    }
                                }
                                Text {
                                    width: 44; height: 28
                                    text: root.blankLines + " 行"
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                    font.family: Theme.fontFamily
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                    color: Theme.textPrimary
                                }
                                Rectangle {
                                    width: 30; height: 28; radius: 8
                                    color: plusMa.containsMouse ? Theme.bgSubtle : "transparent"
                                    Text { anchors.centerIn: parent; text: "+"; font.pixelSize: 15; color: Theme.textPrimary }
                                    MouseArea {
                                        id: plusMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: if (root.blankLines < 10) root.blankLines += 1
                                    }
                                }
                            }
                        }
                    }

                    // Toggle: include title
                    Item {
                        width: titleRow.implicitWidth
                        height: 28
                        anchors.verticalCenter: parent.verticalCenter
                        Row {
                            id: titleRow
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 7
                            Rectangle {
                                width: 16; height: 16; radius: 4
                                color: root.includeTitle ? Theme.accent : "transparent"
                                border.width: 1.5
                                border.color: root.includeTitle ? Theme.accent : Theme.borderStrong
                                anchors.verticalCenter: parent.verticalCenter
                                Text {
                                    anchors.centerIn: parent
                                    visible: root.includeTitle
                                    text: "✓"
                                    font.pixelSize: 10
                                    font.weight: Font.Bold
                                    color: "#FFFFFF"
                                }
                            }
                            Text {
                                text: "包含文件名标题"
                                font.family: Theme.fontFamily
                                font.pixelSize: 12
                                color: Theme.textPrimary
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                        MouseArea {
                            anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: root.includeTitle = !root.includeTitle
                        }
                    }

                    // Toggle: include divider
                    Item {
                        width: divRow.implicitWidth
                        height: 28
                        anchors.verticalCenter: parent.verticalCenter
                        Row {
                            id: divRow
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 7
                            Rectangle {
                                width: 16; height: 16; radius: 4
                                color: root.includeDivider ? Theme.accent : "transparent"
                                border.width: 1.5
                                border.color: root.includeDivider ? Theme.accent : Theme.borderStrong
                                anchors.verticalCenter: parent.verticalCenter
                                Text {
                                    anchors.centerIn: parent
                                    visible: root.includeDivider
                                    text: "✓"
                                    font.pixelSize: 10
                                    font.weight: Font.Bold
                                    color: "#FFFFFF"
                                }
                            }
                            Text {
                                text: "添加分隔线"
                                font.family: Theme.fontFamily
                                font.pixelSize: 12
                                color: Theme.textPrimary
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                        MouseArea {
                            anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: root.includeDivider = !root.includeDivider
                        }
                    }
                }
            }

            // Live preview area
            Item {
                width: parent.width
                height: parent.height - 184

                Rectangle {
                    anchors.fill: parent
                    anchors.margins: 20
                    radius: 8
                    color: Theme.bgSubtle
                    border.width: 1
                    border.color: Theme.borderHairline

                    ScrollView {
                        id: previewScroll
                        anchors.fill: parent
                        anchors.margins: 14
                        clip: true
                        contentWidth: availableWidth

                        TextArea {
                            width: previewScroll.availableWidth
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextArea.Wrap
                            text: root.mergedCount > 0 ? root.mergedText : "暂无已完成的转写文案"
                            font.family: Theme.fontFamily
                            font.pixelSize: 13
                            color: root.mergedCount > 0 ? Theme.textPrimary : Theme.textMuted
                            background: null
                        }
                    }
                }
            }

            // Footer
            Item {
                width: parent.width
                height: 66
                Rectangle {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    height: 1; color: Theme.borderHairline
                }

                Text {
                    anchors.left: parent.left
                    anchors.leftMargin: 24
                    anchors.right: footerBtns.left
                    anchors.rightMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    visible: root.mergedCount > 0
                    text: root.autoExportDir.length > 0
                          ? ("直接导出至：" + root.autoExportDir + "\\" + root.suggestedName)
                          : ("默认文件名：" + root.suggestedName)
                    font.family: Theme.fontFamily
                    font.pixelSize: 11
                    color: root.autoExportDir.length > 0 ? Theme.accent : Theme.textMuted
                    elide: Text.ElideMiddle
                }

                Row {
                    id: footerBtns
                    anchors.right: parent.right; anchors.rightMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 10

                    PillButton {
                        text: "取消"
                        variant: "ghost"
                        h: 36; padX: 14
                        onClicked: root.close()
                    }
                    PillButton {
                        text: "复制全部"
                        variant: "secondary"
                        disabled: root.mergedCount === 0
                        h: 36; padX: 16
                        onClicked: bridge.copyText(root.mergedText)
                    }
                    PillButton {
                        text: root.autoExportDir.length > 0 ? "一键直接导出" : "导出合并 TXT"
                        variant: "primary"
                        disabled: root.mergedCount === 0
                        h: 36; padX: 18
                        onClicked: {
                            if (bridge.exportMergedText(root.mergedText)) {
                                root.close()
                            }
                        }
                    }
                }
            }
        }
    }
}
