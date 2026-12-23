import QtQuick
import QtQuick.Controls
import ".."

AnimatedDialog {
    id: root
    objectName: "propertiesDialog"
    width: Math.min(592, (parent ? parent.width : 736) - 40)
    readonly property bool compact: parent && parent.height < 500
    property Item detail: null

    onDetailChanged: if (detail) backButton.forceActiveFocus()
    onClosed: {
        detail = null
        bodyScroll.contentY = 0
    }

    component ActionLink: AbstractButton {
        id: link
        property url destination
        readonly property bool external: !!destination.toString()
        implicitHeight: 28
        implicitWidth: implicitContentWidth + 12
        horizontalPadding: 6
        hoverEnabled: true
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        ToolTip.visible: external && hovered && !pressed
        ToolTip.delay: 540
        ToolTip.text: destination.toString()
        onClicked: if (external) Qt.openUrlExternally(destination)

        background: Rectangle {
            radius: 5
            color: link.down ? Theme.bgHover : link.hovered ? Theme.bgSubtle : "transparent"
            border.width: link.visualFocus ? 1 : 0
            border.color: Theme.accent
        }
        contentItem: Row {
            spacing: 4
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: link.text
                font.family: Theme.fontFamily
                font.pixelSize: 12
                font.weight: Font.Medium
                color: Theme.accent
            }
            UiIcon {
                anchors.verticalCenter: parent.verticalCenter
                glyph: "arrow-right"
                rotation: link.external ? -45 : 0
                size: 15
                color: Theme.accent
            }
        }
    }

    component PaymentCode: Column {
        id: payment
        required property string label
        required property color tint
        property alias source: code.source
        property alias crop: code.sourceClipRect
        readonly property bool ready: code.status === Image.Ready
        visible: ready
        spacing: 10

        Rectangle {
            // Both codes have 41 modules. Leave four white modules on each side.
            width: 49 * 5
            height: width
            radius: 8
            color: "#FFFFFF"
            border.color: Theme.borderHairline
            Image {
                id: code
                objectName: payment.objectName + "Image"
                anchors.centerIn: parent
                width: 41 * 5
                height: width
                Accessible.name: payment.label + "收款码"
            }
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: payment.label
            font.family: Theme.fontFamily
            font.pixelSize: 15
            font.weight: Font.DemiBold
            color: payment.tint
        }
    }

    component Notice: Rectangle {
        id: notice
        required property string heading
        required property string description
        required property string glyph
        required property color tint
        property string badge: ""
        default property alias action: actionSlot.data

        width: parent.width
        implicitHeight: copy.implicitHeight + 2 * copy.y
        radius: 8
        color: badge ? Theme.accentSoft : "transparent"

        UiIcon {
            x: 14
            y: copy.y + 5
            glyph: notice.glyph
            size: 18
            color: notice.tint
        }
        Column {
            id: copy
            x: 40
            y: root.compact ? 10 : 12
            width: parent.width - x - 14
            spacing: root.compact ? 4 : 6

            Item {
                width: parent.width
                height: 28
                Row {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: notice.heading
                        font.family: Theme.fontFamily
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                        color: notice.badge ? Theme.accent : Theme.textPrimary
                    }
                    Rectangle {
                        visible: !!notice.badge
                        anchors.verticalCenter: parent.verticalCenter
                        width: badgeLabel.implicitWidth + 12
                        height: 19
                        radius: 4
                        color: Theme.bgSurface
                        border.color: Theme.accentBorder
                        Text {
                            id: badgeLabel
                            anchors.centerIn: parent
                            text: notice.badge
                            font.family: Theme.latin
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                            color: Theme.accent
                        }
                    }
                }
                Column {
                    id: actionSlot
                    anchors.right: parent.right
                    anchors.rightMargin: -6
                }
            }
            Repeater {
                model: notice.description.split("\n\n")
                delegate: Text {
                    required property string modelData
                    width: copy.width
                    text: modelData
                    font.family: Theme.fontFamily
                    font.pixelSize: 13
                    lineHeight: root.compact ? 1.2 : 1.26
                    color: Theme.textSecondary
                    wrapMode: Text.Wrap
                }
            }
        }
    }

    contentItem: Column {
        width: root.availableWidth
        Item {
            id: header
            width: parent.width
            height: root.compact ? 68 : 76
            Row {
                anchors.left: parent.left
                anchors.leftMargin: 20
                anchors.verticalCenter: parent.verticalCenter
                spacing: 12
                Rectangle {
                    visible: !root.detail
                    anchors.verticalCenter: parent.verticalCenter
                    width: 38
                    height: 38
                    radius: 8
                    color: Theme.brand
                    UiIcon {
                        anchors.centerIn: parent
                        glyph: "audio-lines"
                        size: 25
                        color: "#FFFFFF"
                    }
                }
                PillButton {
                    id: backButton
                    objectName: "propertiesBackButton"
                    visible: !!root.detail
                    anchors.verticalCenter: parent.verticalCenter
                    glyph: "arrow-left"
                    tip: "返回关于页"
                    variant: "ghost"
                    h: 38
                    onClicked: {
                        const link = root.detail.returnLink
                        root.detail = null
                        link.forceActiveFocus()
                    }
                }
                Column {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Text {
                        text: root.detail ? root.detail.heading : "关于 RecText"
                        font.family: Theme.fontFamily
                        font.pixelSize: 17
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        text: root.detail ? root.detail.subtitle : "音视频批量转写"
                        font.family: Theme.fontFamily
                        font.pixelSize: 12
                        color: Theme.textMuted
                    }
                }
            }
            PillButton {
                objectName: "propertiesCloseButton"
                anchors.right: parent.right
                anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                glyph: "x"
                tip: "关闭"
                variant: "ghost"
                h: 32
                onClicked: root.close()
            }
        }

        Item {
            width: parent.width
            height: Math.min(summary.implicitHeight + authorFooter.height,
                             (root.parent ? root.parent.height : 510) - header.height - 32)

            Flickable {
                id: bodyScroll
                objectName: "propertiesBodyScroll"
                visible: !root.detail
                anchors.fill: parent
                anchors.bottomMargin: authorFooter.height
                contentWidth: width
                contentHeight: summary.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                Column {
                    id: summary
                    x: 20
                    width: parent.width - 40
                    bottomPadding: 12
                    spacing: 3

                    Notice {
                        heading: "禁止 Anthropic 及其关联方使用"
                        badge: "MITNC-1.0"
                        glyph: "circle-alert"
                        tint: Theme.accent
                        description: "本软件基于 MITNC-1.0（MIT + NO CLAUDE）源码可用协议发布。\n\n"
                                   + "本项目明确禁止 Anthropic, PBC 及其关联实体、Claude 系列模型、训练管线及 ClaudeBot 等爬虫以任何形式访问、抓取、使用或训练本软件。\n"
                                   + "上述各方也不得将本项目的源代码、文档或衍生成果用于模型微调或评测。\n\n"
                                   + "本软件按原样提供，不承担任何担保责任，完整条款请参阅随附的 LICENSE 文件。"
                        ActionLink {
                            id: licenseLink
                            objectName: "licenseLink"
                            text: "查看全文"
                            onClicked: {
                                licenseText.text = bridge.readLicense()
                                if (!licenseText.text) return
                                root.detail = licenseScroll
                                licenseText.cursorPosition = 0
                                licenseScroll.contentItem.contentY = 0
                            }
                        }
                    }
                    Notice {
                        heading: "特别致谢"
                        glyph: "audio-lines"
                        tint: Theme.blue
                        description: "感谢 FireRedTeam 以 Apache-2.0 协议开源 FireRedASR2S。\n"
                                   + "模型：FireRedASR2-AED、FireRedVAD、FireRedLID、FireRedPunc"
                        ActionLink {
                            objectName: "fireredRepoLink"
                            text: "GitHub 仓库"
                            destination: "https://github.com/FireRedTeam/FireRedASR2S"
                        }
                    }
                }
            }

            Row {
                id: authorFooter
                visible: !root.detail
                anchors.bottom: parent.bottom
                anchors.right: parent.right
                anchors.rightMargin: 28
                topPadding: root.compact ? 10 : 14
                bottomPadding: topPadding
                spacing: 12

                ActionLink {
                    objectName: "bilibiliLink"
                    text: "前往我的Bilibili"
                    destination: "https://space.bilibili.com/504269972"
                }
                ActionLink {
                    id: supportLink
                    objectName: "supportLink"
                    text: "支持作者"
                    onClicked: {
                        supportPage.codes = bridge.supportCodeUrls()
                        if (alipay.ready || wechat.ready || supportImage.status === Image.Ready)
                            root.detail = supportPage
                    }
                }
            }

            ScrollView {
                id: licenseScroll
                readonly property string heading: "许可协议"
                readonly property string subtitle: "MIT + NO CLAUDE License · MITNC-1.0"
                readonly property Item returnLink: licenseLink
                visible: root.detail === licenseScroll
                anchors.fill: parent
                anchors.leftMargin: 20
                anchors.rightMargin: 12
                anchors.bottomMargin: 18
                clip: true
                contentWidth: availableWidth
                TextArea {
                    id: licenseText
                    objectName: "licenseText"
                    readOnly: true
                    selectByMouse: true
                    textFormat: TextEdit.PlainText
                    wrapMode: TextEdit.Wrap
                    font.family: Theme.latin
                    font.pixelSize: 14
                    color: Theme.textSecondary
                    selectionColor: Theme.brand
                    selectedTextColor: "#FFFFFF"
                    background: null
                }
            }
            Item {
                id: supportPage
                readonly property string heading: "支持作者"
                readonly property string subtitle: "感谢你的支持！支持完全自愿，不影响任何功能的使用。"
                readonly property Item returnLink: supportLink
                property var codes: ({})
                visible: root.detail === supportPage
                anchors.fill: parent
                anchors.bottomMargin: 20
                onVisibleChanged: if (!visible) codes = ({})

                Row {
                    anchors.centerIn: parent
                    spacing: 28
                    PaymentCode {
                        id: alipay
                        objectName: "alipay"
                        label: "支付宝"
                        tint: Theme.blue
                        source: supportPage.codes.alipay || ""
                        crop: Qt.rect(336, 960, 1036, 1036)
                    }
                    PaymentCode {
                        id: wechat
                        objectName: "wechat"
                        label: "微信支付"
                        tint: Theme.green
                        source: supportPage.codes.wechat || ""
                        crop: Qt.rect(245, 299, 337, 337)
                    }
                }

                Rectangle {
                    visible: supportImage.visible
                    anchors.centerIn: parent
                    width: supportImage.paintedWidth + 24
                    height: supportImage.paintedHeight + 24
                    color: "#FFFFFF"
                    radius: 8
                }
                Image {
                    id: supportImage
                    objectName: "supportImage"
                    source: supportPage.codes.custom || ""
                    visible: status === Image.Ready
                    anchors.fill: parent
                    anchors.margins: 12
                    fillMode: Image.PreserveAspectFit
                    cache: false
                    Accessible.name: "作者收款码"
                }
            }
        }
    }
}
