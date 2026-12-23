import QtQuick
import "."

Window {
    id: root

    width: 360
    height: 208
    minimumWidth: width
    maximumWidth: width
    minimumHeight: height
    maximumHeight: height
    visible: true
    title: "RecText"
    color: Theme.bgSurface
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    signal mainReady(QtObject mainWindow)

    function prepareMain(source: url) {
        // Keep the main window independent when the splash closes.
        mainLoader.setSource(source, { visible: false, transientParent: null })
    }

    Loader {
        id: mainLoader
        objectName: "mainLoader"
        asynchronous: true
        readonly property bool canPresent: status === Loader.Ready && !bridge.startupPending
        onCanPresentChanged: if (canPresent) root.mainReady(item)
        onStatusChanged: if (status === Loader.Error) root.mainReady(null)
    }

    Rectangle {
        anchors.fill: parent
        color: Theme.bgSurface
        border.width: bridge.win11Rounded ? 0 : 1
        border.color: Theme.borderStrong
        radius: bridge.win11Rounded ? 0 : 8

        Rectangle {
            width: parent.width
            height: 3
            radius: 1.5
            color: Theme.accent
            anchors.top: parent.top
        }

        Column {
            // The animator takes its endpoints before the first anchor layout.
            width: root.width - 64
            anchors.centerIn: parent
            spacing: 24
            scale: 0.95 + 0.05 * root.opacity

            Row {
                spacing: 12

                Image {
                    objectName: "startupIcon"
                    width: 44
                    height: 44
                    source: "../../data/rectext.png"
                    fillMode: Image.PreserveAspectFit
                    mipmap: true
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "RecText"
                    font.family: Theme.fontFamily
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
            }

            Column {
                width: parent.width
                spacing: 12

                Text {
                    width: parent.width
                    text: bridge.engineStatus.activeBackend === "auto"
                          ? "正在检测显卡与识别模型…"
                          : "正在加载识别模型，请稍候…"
                    font.family: Theme.fontFamily
                    font.pixelSize: 14
                    color: Theme.textSecondary
                }

                Rectangle {
                    id: loadingTrack
                    width: parent.width
                    height: 6
                    radius: height / 2
                    color: Theme.borderHairline
                    clip: true

                    Rectangle {
                        id: indicator
                        objectName: "startupIndicator"
                        width: parent.width * 0.34
                        height: parent.height
                        radius: parent.radius
                        color: Theme.accent
                        x: -width

                        // Keep moving on the render thread during native window creation.
                        XAnimator on x {
                            running: root.visible && loadingTrack.width > 0
                            loops: Animation.Infinite
                            from: -indicator.width
                            to: loadingTrack.width
                            duration: 1600
                            easing.type: Easing.Linear
                        }
                    }
                }
            }
        }
    }
}
