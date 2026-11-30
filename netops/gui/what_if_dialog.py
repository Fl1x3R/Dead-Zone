"""
gui/what_if_dialog.py
=====================
«Що, якби» з вузлами (F-2.6, версія 0.4.5): діалог уявного вузла - другого роутера, mesh-точки,
комутатора чи LTE-модема з резервним каналом до інтернету. Вузол існує лише в пам'яті графа.
"""

from __future__ import annotations

from typing import Dict, List

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLineEdit, QVBoxLayout,
)

from netops.core.labels import node_type_label
from netops.core.models import Node, NodeType
from netops.i18n import N_, _

# Що можна додати уявно (тип вузла, назва за замовчуванням)
_KINDS = (
    (NodeType.ROUTER, N_("Second router / mesh point")),
    (NodeType.SWITCH, N_("Switch / wired connection")),
    (NodeType.ROUTER, N_("LTE modem (backup uplink)")),
)


class WhatIfNodeDialog(QDialog):
    def __init__(self, candidates: List[Node], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("What if: add a node"))
        self.setMinimumWidth(420)
        lyt = QVBoxLayout(self)
        form = QFormLayout()

        self._cmb_kind = QComboBox()
        for idx, (node_type, title) in enumerate(_KINDS):
            self._cmb_kind.addItem(_(title), idx)
        self._cmb_kind.currentIndexChanged.connect(self._on_kind_changed)
        form.addRow(_("What to add:"), self._cmb_kind)

        self._txt_name = QLineEdit()
        self._txt_name.setMaxLength(40)
        form.addRow(_("Name:"), self._txt_name)

        self._cmb_connect = QComboBox()
        for node in candidates:
            self._cmb_connect.addItem(f"{node.display_name()} ({node_type_label(node.node_type)})", node.id)
        form.addRow(_("Connect to:"), self._cmb_connect)

        self._spn_capacity = QDoubleSpinBox()
        self._spn_capacity.setRange(1, 100000)
        self._spn_capacity.setDecimals(0)
        self._spn_capacity.setValue(1000)
        self._spn_capacity.setSuffix(" " + _("Mbps"))
        form.addRow(_("Link capacity:"), self._spn_capacity)

        self._chk_uplink = QCheckBox(_("Has its own internet connection (backup uplink)"))
        self._chk_uplink.toggled.connect(lambda on: self._spn_uplink.setEnabled(on))
        form.addRow(self._chk_uplink)
        self._spn_uplink = QDoubleSpinBox()
        self._spn_uplink.setRange(1, 100000)
        self._spn_uplink.setDecimals(0)
        self._spn_uplink.setValue(100)
        self._spn_uplink.setSuffix(" " + _("Mbps"))
        self._spn_uplink.setEnabled(False)
        form.addRow(_("Uplink capacity:"), self._spn_uplink)
        lyt.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lyt.addWidget(buttons)
        self._on_kind_changed(0)

    def _on_kind_changed(self, index: int) -> None:
        node_type, title = _KINDS[max(index, 0)]
        self._txt_name.setText(_(title))
        lte = index == 2
        self._chk_uplink.setChecked(lte)
        if lte:
            self._spn_capacity.setValue(1000)
            self._spn_uplink.setValue(50)

    def values(self) -> Dict[str, object]:
        node_type, _title = _KINDS[self._cmb_kind.currentIndex()]
        return {
            "name": self._txt_name.text().strip(),
            "node_type": node_type,
            "connect_to": self._cmb_connect.currentData(),
            "capacity_bps": self._spn_capacity.value() * 1e6,
            "uplink_bps": self._spn_uplink.value() * 1e6 if self._chk_uplink.isChecked() else 0.0,
        }
