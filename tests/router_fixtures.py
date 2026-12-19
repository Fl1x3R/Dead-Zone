"""Відтворення відповідей роутерів з фікстур tests/fixtures/routers/*.json через pytest-httpserver.

Формат фікстури:
    {"_source": "звідки взято формат", "password": "очікуваний пароль (для ubus/логінів)",
     "routes": [{"method": "GET", "path": "/rest/system/resource", "status": 200,
                 "json": ... | "text": "..." | "xml": "...", "headers": {...}},
                {"method": "POST", "path": "/ubus", "ubus": {"session.login": {...}, "iwinfo.assoclist:wlan0": {...}}},
                {"method": "POST", "path": "/upnp/control/hosts", "soap": {"Action": {...} | [{...}, ...] | {"fault": "401"}}}]}
Фікстури складено за публічною документацією API, а не записано з живих роутерів.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from werkzeug.wrappers import Response

FIXTURES = Path(__file__).parent / "fixtures" / "routers"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def serve(httpserver, name: str, base: str = "") -> dict:
    """Зареєструвати всі маршрути фікстури. base - префікс шляху (для проксі UniFi OS тощо)."""
    fx = load(name)
    for route in fx["routes"]:
        httpserver.expect_request(base + route["path"], method=route["method"]).respond_with_handler(
            _handler(route, fx))
    return fx


def _handler(route: dict, fx: dict):
    """
    Додаткові умови маршруту (LTE-роутери, 0.4.4):
        "require_cookie": {"SessionID": "logged"} - інакше відповідь з "else"
        "expect_body": "підрядок" - тіло запиту має його містити, інакше "else"
        "by_arg": {"arg": "cmd", "map": {"LD": {...}, "*": {...}}} - відповідь за параметром запиту
    """
    def handle(request):
        cookies = route.get("require_cookie")
        if cookies and any(request.cookies.get(k) != v for k, v in cookies.items()):
            return _handler(route["else"], fx)(request)
        needle = route.get("expect_body")
        if needle is not None and needle not in request.get_data(as_text=True):
            return _handler(route["else"], fx)(request)
        if "by_arg" in route:
            spec = route["by_arg"]
            value = request.args.get(spec["arg"]) or request.form.get(spec["arg"]) or ""
            sub = spec["map"].get(value) or spec["map"].get("*")
            if sub is None:
                return Response("", status=404)
            return _handler(sub, fx)(request)
        if "tplink" in route:
            return _tplink(request, route["tplink"], fx)
        if "sim" in route:
            from tests.router_sims import handle
            return handle(request, route, fx)
        if "xiaomi_login" in route:
            return _xiaomi_login(request, route["xiaomi_login"], fx)
        if "ubus" in route:
            return _ubus(request, route["ubus"], fx.get("password", ""))
        if "soap" in route:
            return _soap(request, route["soap"])
        if "by_action" in route:                       # SOAP з довільними відповідями (NETGEAR)
            action = request.headers.get("SOAPAction", "").split("#")[-1]
            sub = route["by_action"].get(action) or route["by_action"]["*"]
            return Response(sub["text"], status=sub.get("status", 200), content_type="text/xml")
        headers = route.get("headers", {})
        status = route.get("status", 200)
        if "json" in route:
            return Response(json.dumps(route["json"]), status=status, headers=headers,
                            content_type="application/json")
        if "xml" in route:
            return Response(route["xml"], status=status, headers=headers, content_type="text/xml")
        return Response(route.get("text", ""), status=status, headers=headers, content_type="text/html")
    return handle


def _ubus(request, table: dict, password: str):
    body = request.get_json()
    if body.get("method") == "list":
        return _rpc({"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32002, "message": "Access denied"}})
    sid, obj, method, args = body["params"]
    if (obj, method) == ("session", "login"):
        if args.get("password") != password:
            return _rpc({"jsonrpc": "2.0", "id": 1, "result": [6]})
        return _rpc({"jsonrpc": "2.0", "id": 1, "result": [0, {"ubus_rpc_session": "f" * 32, "timeout": 300}]})
    if sid != "f" * 32:
        return _rpc({"jsonrpc": "2.0", "id": 1, "error": {"code": -32002, "message": "Access denied"}})
    key = f"{obj}.{method}" + (f":{args['device']}" if "device" in args else "") + \
          (f":{args['name']}" if "name" in args else "")
    if key not in table:
        return _rpc({"jsonrpc": "2.0", "id": 1, "result": [4]})       # METHOD_NOT_FOUND
    return _rpc({"jsonrpc": "2.0", "id": 1, "result": [0, table[key]]})


def _tplink_state(fx: dict) -> dict:
    """Ключі імітатора TP-Link (1024 біти: cryptography не генерує 512-бітні, як у справжніх роутерах)."""
    if "_tplink" not in fx:
        from cryptography.hazmat.primitives.asymmetric import rsa

        fx["_tplink"] = {"pwd": rsa.generate_private_key(65537, 1024),
                         "sign": rsa.generate_private_key(65537, 1024), "aes": None}
    return fx["_tplink"]


def _rsa_decrypt_hex(private_key, hex_text: str) -> str:
    from cryptography.hazmat.primitives.asymmetric import padding

    width = private_key.key_size // 8 * 2
    return "".join(private_key.decrypt(bytes.fromhex(hex_text[i:i + width]), padding.PKCS1v15()).decode()
                   for i in range(0, len(hex_text), width))


def _pub(private_key) -> list:
    nums = private_key.public_key().public_numbers()
    return [format(nums.n, "x"), format(nums.e, "x")]


def _tplink(request, spec: dict, fx: dict):
    """
    Імітатор вебінтерфейсу TP-Link Archer (LuCI): справді розшифровує підпис (RSA) і дані (AES), перевіряє
    md5(логін + пароль), пароль і seq, шифрує відповіді ключем сесії - як описано в драйвері tplink.py.
    """
    from urllib.parse import parse_qs, unquote

    from netops.collectors.router.drivers.tplink import aes_decrypt_b64, aes_encrypt_b64

    state = _tplink_state(fx)
    form = request.args.get("form", "")
    body = request.get_data(as_text=True)
    if form in ("keys", "auth") and "operation=read" in body:
        if form == "keys":
            return _rpc({"success": True, "data": {"password": _pub(state["pwd"])}})
        return _rpc({"success": True, "data": {"key": _pub(state["sign"]), "seq": spec["seq"]}})
    fields = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
    sign = _rsa_decrypt_hex(state["sign"], fields.get("sign", ""))
    params = dict(part.split("=", 1) for part in sign.split("&"))
    data = unquote(fields.get("data", ""))
    if int(params["s"]) != spec["seq"] + len(data):
        return Response("bad seq", status=403)
    if form == "login":
        key, iv = params["k"], params["i"]
        state["aes"] = (key, iv)
        plain = dict(p.split("=", 1) for p in aes_decrypt_b64(data, key, iv).split("&"))
        password = _rsa_decrypt_hex(state["pwd"], plain["password"])
        expected = hashlib.md5((spec["username"] + fx["password"]).encode()).hexdigest()
        if password != fx["password"] or params["h"] != expected:
            answer = {"success": False, "errorcode": "login failed", "data": {"failureCount": 1}}
            return _rpc({"data": aes_encrypt_b64(json.dumps(answer), key, iv)})
        answer = {"success": True, "data": {"stok": spec["stok"], "model": spec.get("model", "")}}
        return Response(json.dumps({"data": aes_encrypt_b64(json.dumps(answer), key, iv)}),
                        headers={"Set-Cookie": "sysauth=s1; path=/cgi-bin/luci"}, content_type="application/json")
    if request.cookies.get("sysauth") != "s1" or state["aes"] is None:
        return Response("", status=403)
    key, iv = state["aes"]
    if aes_decrypt_b64(data, key, iv) != "operation=read":
        return Response("bad request", status=400)
    answer = {"success": True, "data": spec["status"]}
    return _rpc({"data": aes_encrypt_b64(json.dumps(answer), key, iv)})


def _xiaomi_login(request, spec: dict, fx: dict):
    """
    Імітатор входу MiWiFi: перевіряє hash(nonce + hash(пароль + key)) обраним роутером алгоритмом
    (spec["algo"]: sha1 | sha256), формат nonce і logtype; відповідає token або code 401.
    """
    from netops.collectors.router.drivers.xiaomi import password_hash

    form = request.form
    nonce = form.get("nonce", "")
    fx.setdefault("_xiaomi_attempts", []).append(nonce)
    ok_nonce = re.fullmatch(r"0_[^_]+_\d+_\d+", nonce) is not None
    expected = password_hash(fx["password"], spec["key"], nonce, spec["algo"])
    if ok_nonce and form.get("logtype") == "2" and form.get("username") == "admin" \
            and form.get("password") == expected:
        return _rpc({"code": 0, "token": spec["token"], "url": "/cgi-bin/luci/;stok=x/web/home"})
    return _rpc({"code": 401, "msg": "not auth"})


def _rpc(payload: dict):
    return Response(json.dumps(payload), content_type="application/json")


def _soap(request, table: dict):
    action = request.headers.get("SOAPAction", "").strip('"').split("#")[-1]
    service = request.headers.get("SOAPAction", "").strip('"').split("#")[0]
    answer = table.get(action)
    if answer is None or (isinstance(answer, dict) and "fault" in answer):
        code = answer["fault"] if answer else "401"
        xml = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
               '<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>'
               f'<UPnPError xmlns="urn:dslforum-org:control-1-0"><errorCode>{code}</errorCode>'
               '<errorDescription>Invalid Action</errorDescription></UPnPError></detail></s:Fault>'
               '</s:Body></s:Envelope>')
        return Response(xml, status=500, content_type="text/xml")
    if isinstance(answer, list):                                       # GetGenericHostEntry за NewIndex
        idx = int(re.search(r"<NewIndex>(\d+)</NewIndex>", request.get_data(as_text=True)).group(1))
        answer = answer[idx]
    fields = "".join(f"<{k}>{v}</{k}>" for k, v in answer.items())
    xml = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
           's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
           f'<u:{action}Response xmlns:u="{service}">{fields}</u:{action}Response></s:Body></s:Envelope>')
    return Response(xml, content_type="text/xml")
