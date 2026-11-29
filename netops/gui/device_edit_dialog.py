"""
gui/device_edit_dialog.py
==========================
Діалог редагування пристрою: власна назва, тип, нотатки, позначка «свій» (версія 0.4.3).
Відкривається з панелі деталей топології та з таблиці пристроїв; зберігає одним викликом
`NetworkGraph.set_overrides`.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QTextEdit, QVBoxLayout,
)

from netops.core.labels import node_type_label
from netops.core.models import DeviceOverride, Node, NodeType
from netops.i18n import _, pgettext

# Типи, які можна призначити вручну: хоп і «Інтернет» - не пристрої LAN
ASSIGNABLE_TYPES = tuple(t for t in NodeType if t not in (NodeType.HOP, NodeType.INTERNET))


class DeviceEditDialog(QDialog):
    """Форма: назва, тип, нотатки, «свій пристрій» - для одного вузла LAN."""

    def __init__(self, node: Node, override: Optional[DeviceOverride], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(pgettext("dialog title", "Edit device"))

        lyt = QVBoxLayout(self)

        self._lbl_name = QLabel(_("Name (leave empty to use the detected one):"))
        lyt.addWidget(self._lbl_name)
        self._txt_name = QLineEdit(override.custom_name if override and override.custom_name else "")
        self._txt_name.setPlaceholderText(node.hostname or node.ip or node.mac or "")
        lyt.addWidget(self._txt_name)

        self._lbl_type = QLabel(_("Type:"))
        lyt.addWidget(self._lbl_type)
        self._cmb_type = QComboBox()
        self._cmb_type.addItem(_("Detected automatically ({type})").format(type=node_type_label(node.node_type)), None)
        for t in ASSIGNABLE_TYPES:
            self._cmb_type.addItem(node_type_label(t), t)
        if override and override.custom_type is not None:
            idx = self._cmb_type.findData(override.custom_type)
            if idx >= 0:
                self._cmb_type.setCurrentIndex(idx)
        lyt.addWidget(self._cmb_type)

        self._lbl_notes = QLabel(_("Notes:"))
        lyt.addWidget(self._lbl_notes)
        self._txt_notes = QTextEdit(override.notes if override else "")
        self._txt_notes.setFixedHeight(70)
        lyt.addWidget(self._txt_notes)

        self._chk_trusted = QCheckBox(_("This is my own device (trusted)"))
        self._chk_trusted.setChecked(bool(override and override.trusted))
        lyt.addWidget(self._chk_trusted)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        lyt.addWidget(self._buttons)

    def values(self) -> dict:
        """Значення форми: name, node_type (Optional[NodeType]), notes, trusted."""
        return {
            "name": self._txt_name.text().strip(),
            "node_type": self._cmb_type.currentData(),
            "notes": self._txt_notes.toPlainText().strip(),
            "trusted": self._chk_trusted.isChecked(),
        }
