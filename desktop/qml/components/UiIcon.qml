import QtQuick
import QtQuick.Controls.impl
import ".."

IconImage {
    property string glyph
    property int size: 18
    width: visible ? size : 0
    height: size
    source: glyph ? Qt.resolvedUrl("../icons/" + glyph + ".svg") : ""
    sourceSize: Qt.size(size, size)
    color: Theme.textSecondary
}
