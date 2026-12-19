"""
Імітатори вебінтерфейсів роутерів для нових драйверів (бета): справді перевіряють криптографію входу,
токени й cookie так, як описано в докстрінгах драйверів. Маршрут фікстури: {"sim": "<назва>", ...}.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import xml.etree.ElementTree as ET

from werkzeug.wrappers import Response


def handle(request, route: dict, fx: dict):
    return _SIMS[route["sim"]](request, route, fx)


def _json(payload, status=200, cookie=""):
    headers = {"Set-Cookie": cookie} if cookie else {}
    return Response(json.dumps(payload), status=status, headers=headers, content_type="application/json")


# --- D-Link HNAP ------------------------------------------------------------------------------------
def _dlink(request, route, fx):
    from netops.collectors.router.drivers.dlink import XMLNS, hmac_md5_upper

    if request.method == "GET":
        return Response(route["device_settings"], content_type="text/xml")
    state = fx.setdefault("_dlink", {"challenge": "CH4LL3NG3", "public_key": "PUBK3Y", "cookie": "uid42"})
    private = hmac_md5_upper(state["public_key"] + fx["password"], state["challenge"])
    action = request.headers.get("SOAPAction", "")
    method = action.strip('"').replace(XMLNS, "")
    body = ET.fromstring(request.get_data())
    fields = {el.tag.split("}")[-1]: (el.text or "") for el in body.iter()}

    def answer(inner: str) -> Response:
        return Response('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                        f'<soap:Body><{method}Response xmlns="{XMLNS}">{inner}</{method}Response></soap:Body>'
                        '</soap:Envelope>', content_type="text/xml")

    if method == "Login" and fields.get("Action") == "request":
        return answer(f"<LoginResult>OK</LoginResult><Challenge>{state['challenge']}</Challenge>"
                      f"<Cookie>{state['cookie']}</Cookie><PublicKey>{state['public_key']}</PublicKey>")
    auth = request.headers.get("HNAP_AUTH", "").split(" ")
    signed = len(auth) == 2 and auth[0] == hmac_md5_upper(private, auth[1] + action) \
        and abs(int(auth[1]) - time.time()) < 60 and request.headers.get("Cookie") == f"uid={state['cookie']}"
    if method == "Login":
        ok = signed and fields.get("LoginPassword") == hmac_md5_upper(private, state["challenge"])
        state["logged"] = ok
        return answer(f"<LoginResult>{'success' if ok else 'failed'}</LoginResult>")
    if not (signed and state.get("logged")):
        return Response("", status=401)
    rows = "".join("<ClientInfo>" + "".join(f"<{k}>{v}</{k}>" for k, v in c.items()) + "</ClientInfo>"
                   for c in route["clients"])
    return answer(f"<GetClientInfoResult>OK</GetClientInfoResult><ClientInfoLists>{rows}</ClientInfoLists>")


# --- Huawei WiFi AX ---------------------------------------------------------------------------------
def _huawei_wifi(request, route, fx):
    from netops.collectors.router.drivers.huawei_wifi import client_proof

    state = fx.setdefault("_hw", {"csrf": ("csrf_param_1", "tok1"), "n": 1})
    path = request.path
    if path == "/html/index.html":
        param, token = state["csrf"]
        return Response(f'<html><head><meta name="csrf_param" content="{param}"/>'
                        f'<meta name="csrf_token" content="{token}"/></head><body>HUAWEI</body></html>',
                        content_type="text/html")

    def rotate() -> dict:
        state["n"] += 1
        state["csrf"] = (f"csrf_param_{state['n']}", f"tok{state['n']}")
        return {"csrf_param": state["csrf"][0], "csrf_token": state["csrf"][1]}

    if path.startswith("/api/system/user_login"):
        body = request.get_json()
        if tuple(body.get("csrf", {}).values()) != state["csrf"]:
            return _json({"errcode": 1, "errorCategory": "csrf_error"})
        data = body["data"]
        if path.endswith("login_nonce"):
            state["first"] = data["firstnonce"]
            state["server"] = data["firstnonce"] + "SRV"
            return _json({"err": 0, "servernonce": state["server"], "salt": "a1b2c3d4", "iterations": 100,
                          **rotate()})
        expected = client_proof(fx["password"], "a1b2c3d4", 100, state["first"], state["server"])
        if data.get("clientproof") != expected or data.get("finalnonce") != state["server"]:
            return _json({"err": 0, "errcode": 3, "errorCategory": "user_pass_err", **rotate()})
        return _json({"err": 0, **rotate()}, cookie="SessionID_R3=hw-session; path=/")
    if request.cookies.get("SessionID_R3") != "hw-session":
        return _json({"errcode": 2, "errorCategory": "no_login"})
    if path == "/api/system/deviceinfo":
        return _json(route["deviceinfo"])
    return _json(route["hosts"])


# --- Cudy (LuCI) ------------------------------------------------------------------------------------
def _cudy(request, route, fx):
    state = fx.setdefault("_cudy", {})
    path = request.path
    if path.endswith("/admin/login") and request.method == "POST":
        if not route.get("rsa"):
            return Response("not found", status=404)
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = state.setdefault("rsa", rsa.generate_private_key(65537, 2048))
        pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo)
        return _json({"salt": "0a1b2c3d", "kdfiter": 1000, "nonce": "N0NCE", "key": base64.b64encode(pem).decode()})
    if path.startswith("/cgi-bin/luci/admin/network/devices/devlist"):
        if request.cookies.get("sysauth") != "cudy-ok":
            return Response(route["login_page"], content_type="text/html")
        return Response(route["devlist"], content_type="text/html")
    if request.method == "GET":
        return Response(route["login_page"], content_type="text/html")
    form = request.form
    if route.get("rsa"):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        plain = state["rsa"].decrypt(base64.b64decode(form.get("luci_password", "")),
                                     padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(),
                                                  label=None)).decode()
        passhash = hashlib.pbkdf2_hmac("sha256", fx["password"].encode(), bytes.fromhex("0a1b2c3d"), 1000, 32).hex()
        expected = hashlib.sha256((passhash + "N0NCE").encode()).hexdigest()
        ok = plain == expected
    else:
        h1 = hashlib.sha256((fx["password"] + route["salt"]).encode()).hexdigest()
        ok = form.get("luci_password") == hashlib.sha256((h1 + route["token"]).encode()).hexdigest() \
            and form.get("token") == route["token"] and form.get("_csrf") == "csrf-1"
    ok = ok and form.get("luci_username") == "admin"
    if not ok:
        return Response(route["login_page"], status=403, content_type="text/html")
    return Response("", status=302, headers={"Location": "/cgi-bin/luci/admin/panel",
                                             "Set-Cookie": "sysauth=cudy-ok; path=/cgi-bin/luci"})


# --- ZTE ONT ----------------------------------------------------------------------------------------
def _zte(request, route, fx):
    args = request.args
    kind, tag = args.get("_type"), args.get("_tag")
    if kind == "loginData" and tag == "login_entry" and request.method == "GET":
        return _json({"sess_token": "sess-77", "lockingTime": 0})
    if kind == "loginData" and tag == "login_token":
        return Response("<ajax_response_xml_root>68877896</ajax_response_xml_root>", content_type="text/xml")
    if kind == "loginData" and tag == "login_entry":
        form = request.form
        expected = hashlib.sha256((fx["password"] + "68877896").encode()).hexdigest()
        if form.get("action") == "login" and form.get("_sessionTOKEN") == "sess-77" \
                and form.get("Username") == "admin" and form.get("Password") == expected:
            return _json({"login_need_refresh": True, "loginErrMsg": "", "sess_token": "sess-78"},
                         cookie="SID=zte-ok; path=/")
        return _json({"login_need_refresh": False, "loginErrMsg": "Invalid user name or password"})
    if request.cookies.get("SID") != "zte-ok":
        return Response("<ajax_response_xml_root><IF_ERRORSTR>SessionTimeout</IF_ERRORSTR></ajax_response_xml_root>",
                        content_type="text/xml")
    if kind == "menuView":
        return Response("<html></html>", content_type="text/html")
    obj, rows = route["data"][tag]
    inst = "".join("<Instance>" + "".join(f"<ParaName>{k}</ParaName><ParaValue>{v}</ParaValue>"
                                          for k, v in r.items()) + "</Instance>" for r in rows)
    return Response(f"<ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR><{obj}>{inst}</{obj}>"
                    "</ajax_response_xml_root>", content_type="text/xml")


# --- Huawei ONT -------------------------------------------------------------------------------------
def _huawei_ont(request, route, fx):
    path = request.path
    if path == "/asp/GetRandCount.asp":
        return Response("﻿8b1fa3c2", content_type="text/html; charset=utf-8")
    encoded = base64.b64encode(fx["password"].encode()).decode()
    if path == "/login.cgi":
        form = request.form
        if route.get("cookie_login"):
            cookie = request.headers.get("Cookie", "")
            ok = f"UserName:{route['username']}:PassWord:{encoded}:" in cookie
        else:
            ok = form.get("UserName") == route["username"] and form.get("PassWord") == encoded
        ok = ok and form.get("x.X_HW_Token") == "8b1fa3c2"
        fx.setdefault("_ont_attempts", []).append(ok)
        if not ok:
            return Response("<html>login failed</html>", content_type="text/html")
        return Response("<script>top.location.replace('/index.asp');</script>",
                        headers={"Set-Cookie": "Cookie=sid=ont-ok:Language:english:id=1; path=/"},
                        content_type="text/html")
    if "sid=ont-ok" not in request.headers.get("Cookie", ""):
        return Response("<html><script>window.location='/login.asp'</script></html>", content_type="text/html")
    return Response(route["devices_js"], content_type="text/html")


_SIMS = {"dlink": _dlink, "huawei_wifi": _huawei_wifi, "cudy": _cudy, "zte": _zte, "huawei_ont": _huawei_ont}
