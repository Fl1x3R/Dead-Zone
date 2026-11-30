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
