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
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit, QSpinBox, QTextEdit, QVBoxLayout,
)

from netops.analysis.graph import WATCH_LIMIT, NetworkGraph
from netops.core.labels import node_type_label
from netops.core.models import DeviceOverride, Node, NodeType
from netops.i18n import _, pgettext

# Типи, які можна призначити вручну: хоп і «Інтернет» - не пристрої LAN
ASSIGNABLE_TYPES = tuple(t for t in NodeType if t not in (NodeType.HOP, NodeType.INTERNET))


class DeviceEditDialog(QDialog):
    """Форма: назва, тип, нотатки, «свій пристрій» - для одного вузла LAN."""

    def __init__(self, node: Node, override: Optional[DeviceOverride], parent=None, can_watch: bool = True) -> None:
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

        # Стеження (0.7.0): частий ping і власні пороги; 0 - спільні пороги з налаштувань
        self._chk_watch = QCheckBox(_("Watch this device: check it often and notify when it disappears"))
        self._chk_watch.setChecked(bool(override and override.watched))
        self._chk_watch.setEnabled(can_watch)
        lyt.addWidget(self._chk_watch)
        grid = QGridLayout()
        self._spn_rtt, self._spn_loss = QSpinBox(), QSpinBox()
        self._spn_rtt.setRange(0, 10000)
        self._spn_loss.setRange(0, 100)
        self._spn_rtt.setValue(int((override and override.watch_rtt_ms) or 0))
        self._spn_loss.setValue(int((override and override.watch_loss_pct) or 0))
        for row, (text, spin) in enumerate(((_("Warn if latency is above, ms:"), self._spn_rtt),
                                            (_("Warn if packet loss is above, %:"), self._spn_loss))):
            spin.setSpecialValueText(_("as in the settings"))
            spin.setEnabled(can_watch and self._chk_watch.isChecked())
            self._chk_watch.toggled.connect(spin.setEnabled)
            grid.addWidget(QLabel(text), row, 0)
            grid.addWidget(spin, row, 1)
        lyt.addLayout(grid)
        is_self = bool((node.extra or {}).get("is_self"))         # за цим ПК стежити нема потреби, і межа тут ні до чого
        note = QLabel(_("Suits printers, cameras and servers; sleeping phones may seem gone.") if can_watch or is_self
                      else _("You can watch up to {n} devices at a time.").format(n=WATCH_LIMIT))
        note.setWordWrap(True)
        note.setStyleSheet("color: #737373; font-size: 11px;")
        lyt.addWidget(note)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        lyt.addWidget(self._buttons)

    def values(self) -> dict:
        """Значення форми: name, node_type (Optional[NodeType]), notes, trusted, watch (поля стеження)."""
        return {
            "name": self._txt_name.text().strip(),
            "node_type": self._cmb_type.currentData(),
            "notes": self._txt_notes.toPlainText().strip(),
            "trusted": self._chk_trusted.isChecked(),
            "watch": {"watched": self._chk_watch.isChecked(),
                      "watch_rtt_ms": float(self._spn_rtt.value()) or None,
                      "watch_loss_pct": float(self._spn_loss.value()) or None},
        }


def edit_device(graph: NetworkGraph, node_id: str, parent=None) -> Optional[Node]:
    """Показати форму й зберегти зміни. None - скасовано або пристрій не можна редагувати."""
    node = graph.get_node(node_id)
    if node is None or not graph.can_rename(node_id):
        return None
    dlg = DeviceEditDialog(node, graph.get_override(node_id), parent, can_watch=graph.can_watch(node_id))
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    values = dlg.values()
    return graph.set_overrides(node_id, name=values["name"], node_type=values["node_type"], notes=values["notes"],
                               trusted=values["trusted"], watch=values.get("watch"))
