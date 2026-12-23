import QtQuick
import QtQuick.Controls
import ".."

Dialog {
    parent: Overlay.overlay
    anchors.centerIn: parent
    modal: true
    focus: true
    padding: 0
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

    enter: Transition {
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutQuad }
        NumberAnimation { property: "scale"; from: 0.96; to: 1; duration: Theme.motion; easing.type: Easing.OutCubic }
    }
    exit: Transition {
        NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast; easing.type: Easing.InQuad }
        NumberAnimation { property: "scale"; to: 0.975; duration: Theme.fast; easing.type: Easing.InQuad }
    }
    Overlay.modal: Rectangle {
        color: Theme.scrim
        Behavior on opacity { NumberAnimation { duration: Theme.fast } }
    }
    background: Rectangle {
        color: Theme.bgSurface
        border.width: 1
        border.color: Theme.borderHairline
        radius: 8
    }
}
