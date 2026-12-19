"""
Mercusys (Wi-Fi-роутери на вебінтерфейсі TP-Link LuCI: MR70X, MR80X, MR60X, MR50G, MR47BE тощо).
ЕКСПЕРИМЕНТАЛЬНО: Mercusys - бренд TP-Link; ці моделі мають той самий вхід (RSA + AES, ``/cgi-bin/luci/;stok=``)
і той самий список клієнтів, що й TP-Link Archer (див. tplink.py). Відкритий клієнт tplinkrouterc6u працює з
Mercusys MR60X / MR80X саме цим протоколом; MR70X у його переліку немає - на живому роутері не перевірено.

Окремий драйвер потрібен, щоб у налаштуваннях було видно, що знайдено саме Mercusys: він розпізнає бренд на
сторінці входу. Якщо бренду на сторінці не видно, роутер однаково підхопить драйвер TP-Link Archer.
Лінійка Mercusys Halo (mesh, мобільний застосунок) має інший протокол і цим драйвером не підтримується.
"""

from __future__ import annotations

from netops.collectors.router.drivers.base import DriverError
from netops.collectors.router.drivers.tplink import TplinkDriver, crypto_available

_PAGES = ("/webpages/index.html", "/")


class MercusysDriver(TplinkDriver):
    name = "mercusys"
    title = "Mercusys MR"

    def _is_mercusys(self) -> bool:
        for page in _PAGES:
            try:
                resp = self._get(page)
            except DriverError:
                continue
            if resp.status_code == 200 and "mercusys" in (resp.text or "").lower():
                return True
        return False

    def detect(self) -> bool:
        return crypto_available() and self._is_mercusys() and super().detect()
